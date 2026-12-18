package local.crs.app;

import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;

import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.KeyStore;
import java.security.PrivateKey;
import java.security.Signature;
import java.security.spec.ECGenParameterSpec;

/**
 * 이 폰만의 기기 키 (EC P-256). 폰의 보안 칩(Android Keystore) 안에서 만들어져 밖으로 꺼낼 수 없고,
 * 쓸 때마다 지문(강한 생체 인증)이 있어야 서명할 수 있다. 서버는 승인된 기기의 공개키로만 로그인을 받는다.
 * 지문을 새로 등록하면 이 키는 쓸 수 없게 되어(보안) 다시 가입·승인해야 한다.
 */
final class DeviceKey {
    private static final String ALIAS = "crs_device_v1";

    private DeviceKey() {}

    private static KeyStore ks() throws Exception {
        KeyStore k = KeyStore.getInstance("AndroidKeyStore");
        k.load(null);
        return k;
    }

    static boolean exists() {
        try {
            return ks().containsAlias(ALIAS);
        } catch (Exception e) {
            return false;
        }
    }

    static void delete() {
        try {
            ks().deleteEntry(ALIAS);
        } catch (Exception ignored) {
        }
    }

    /** 새 키를 만들고 공개키(X.509 DER, base64)를 돌려준다 */
    static String create() throws Exception {
        delete();
        KeyPairGenerator g = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, "AndroidKeyStore");
        g.initialize(new KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_SIGN)
                .setAlgorithmParameterSpec(new ECGenParameterSpec("secp256r1"))
                .setDigests(KeyProperties.DIGEST_SHA256)
                .setUserAuthenticationRequired(true)
                .setUserAuthenticationParameters(0, KeyProperties.AUTH_BIOMETRIC_STRONG)
                .setInvalidatedByBiometricEnrollment(true)
                .build());
        KeyPair kp = g.generateKeyPair();
        return Base64.encodeToString(kp.getPublic().getEncoded(), Base64.NO_WRAP);
    }

    /** 지문 확인에 넘길 서명기 (KeyPermanentlyInvalidatedException: 지문이 바뀌어 키를 못 씀) */
    static Signature signer() throws Exception {
        PrivateKey k = (PrivateKey) ks().getKey(ALIAS, null);
        Signature s = Signature.getInstance("SHA256withECDSA");
        s.initSign(k);
        return s;
    }
}
