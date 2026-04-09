import MetaTrader5 as mt5

if not mt5.initialize():
    print("MT5 initialize failed", mt5.last_error())
    exit()

print("Connected!")
info1 = mt5.symbol_info("XAUUSDM")
info2 = mt5.symbol_info("XAUUSDm")
print("XAUUSDM:", info1 is not None)
print("XAUUSDm:", info2 is not None)

# Also check how prices are fetched
if info2 is not None:
    tick = mt5.symbol_info_tick("XAUUSDm")
    if tick:
        print("LTP:", tick.last, "Bid:", tick.bid, "Ask:", tick.ask)
    else:
        print("No tick data for XAUUSDm")
mt5.shutdown()
