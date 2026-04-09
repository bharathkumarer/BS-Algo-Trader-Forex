import MetaTrader5 as mt5

path = r"C:\Program Files\MetaTrader 5 EXNESS\terminal64.exe"
print("Attempting init with path...")
init1 = mt5.initialize(path=path)
print("Init with path:", init1)
if not init1:
    print("Error with path:", mt5.last_error())
else:
    print("Init successful.")
    
mt5.shutdown()
