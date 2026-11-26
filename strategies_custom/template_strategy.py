"""사용자 커스텀 전략 템플릿.

사용 방법:
1. 이 파일을 복사해 원하는 이름으로 저장하세요 (예: strategies_custom/my_strategy.py).
2. `generate_signals(self, df)` 안에 진입/청산 규칙을 작성하세요.
   - 반환값: +1 (롱), -1 (숏), 0 (무포지션/청산)
   - 주의: 미래 데이터 참조(lookahead)를 막기 위해 현재 봉까지의 데이터만 사용하세요.
     시뮬레이터가 i번째 봉의 시그널을 i+1번째 봉의 시가(open)에 체결합니다.
3. CLI로 바로 실행:
   binance-lab run --strategy strategies_custom/my_strategy.py --symbol BTCUSDT --interval 1h --start 2026-07-01 --end 2026-10-31 --leverage 3
"""

from __future__ import annotations

import pandas as pd

from binance_lab.strategies.base import BaseStrategy


class MyCustomStrategy(BaseStrategy):
    name = "my_custom_strategy"
    description = "볼린저 밴드 돌파 샘플 커스텀 전략"

    def __init__(self, window: int = 20, num_std: float = 2.0) -> None:
        self.window = window
        self.num_std = num_std

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        close = df["close"].astype(float)
        ma = close.rolling(self.window).mean()
        std = close.rolling(self.window).std()
        upper = ma + self.num_std * std
        lower = ma - self.num_std * std

        signals = pd.Series(0, index=df.index, dtype=int)
        state = 0
        for i in range(self.window, len(df)):
            price = close.iloc[i]
            if state == 0:
                if price > upper.iloc[i]:
                    state = 1
                elif price < lower.iloc[i]:
                    state = -1
            elif state == 1 and price < ma.iloc[i]:
                state = 0
            elif state == -1 and price > ma.iloc[i]:
                state = 0
            signals.iloc[i] = state
        return signals
