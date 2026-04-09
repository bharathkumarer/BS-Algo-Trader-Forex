import MetaTrader5 as mt5

if not mt5.initialize():
    print("initialize() failed, error code =", mt5.last_error())
else:
    print("MT5 IPC connection established successfully!")
    print("Terminal Info:", mt5.terminal_info())
    mt5.shutdown()
