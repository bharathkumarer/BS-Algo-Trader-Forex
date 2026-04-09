import MetaTrader5 as mt5

path = r"C:\Program Files\MetaTrader 5 EXNESS\terminal64.exe"
init1 = mt5.initialize(path=path)
print("Init with path:", init1)
if not init1:
    init2 = mt5.initialize()
    print("Init fallback:", init2)
    if not init2:
        print("Last error:", mt5.last_error())
        exit(1)

print("Init successful.")
# Read credentials from settings securely or prompt
import json
with open("config/accounts.enc", "rb") as f:
    pass # we can't easily decrypt without the fernet key

print("Attempting to read MT5 server info directly from running terminal:")
info = mt5.terminal_info()
if info:
    print(info)
else:
    print("No terminal info", mt5.last_error())

# Let's check what mt5.account_info() says
acc = mt5.account_info()
if acc:
    print("Account:", acc.login, acc.server)
else:
    print("Not logged in", mt5.last_error())
    
mt5.shutdown()
