import ...


def strategies():
    for watchlist in chart_watchlists:
        for asset in watchlist["assets"]:
            def aasc():  # این اسم یک استراتژی است
                def aasc_setup1(asset, timeframe, last_candle, indicators):
                    # این قسمت ممکن است در آینده مورد ها و متغیر های بیشتری اضاف شود
                    candle_shape_bullish = {
                        "direction": "bull",
                        "conditions": [
                            {
                                "key": "O",
                                "min": 50,
                                "max": 100
                            },
                            {
                                "key": "H",
                                "min": 95,
                                "max": 100
                            },
                            {
                                "key": "L",
                                "min": 0,
                                "max": 15
                            },
                            {
                                "key": "C",
                                "min": 70,
                                "max": 100
                            }
                        ],
                        "body_shadow_rule": {
                            "expr": "2*body < 1*shadow"
                        }
                    }
                    candle_shape_bearish = {
                        "direction": "bear",
                        "conditions": [
                            {
                                "key": "O",
                                "min": 0,
                                "max": 50
                            },
                            {
                                "key": "H",
                                "min": 50,
                                "max": 100
                            },
                            {
                                "key": "L",
                                "min": 0,
                                "max": 5
                            },
                            {
                                "key": "C",
                                "min": 0,
                                "max": 30
                            }
                        ],
                        "body_shadow_rule": {
                            "expr": "2*body < 1*shadow"
                        }
                    }
                    candle_timeframe_filter = [15, 60]
                    sma7_bullish = (low - 5 %) > indicators.sma7 > (low + 5%)
                    sma7_bearish = (high - 5 % ) < indicators.sma7 < (high + 5%)
                    if last_candle == candle_shape_bullish and sma7_bullish:
                        # notification
                        print(
                            f'in {asset} in timeframe {timeframe} bullish {aasc.setup1} detected and marked on chart')

                    if last_candle == candle_shape_bearish and sma7_bearish:
                        # notification
                        print(
                            f'in {asset} in timeframe {timeframe} bearish {aasc.setup1} detected and marked on chart')
