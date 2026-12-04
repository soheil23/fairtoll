"""Generate a fresh EVM keypair. Prints the address; writes the key to the path given.
Testnet use only unless you know what you are doing."""
import sys
from eth_account import Account

acct = Account.create()
out = sys.argv[1] if len(sys.argv) > 1 else None
print("address:", acct.address)
if out:
    with open(out, "w") as f:
        f.write(acct.key.hex() + "\n")
    print("private key written to", out)
else:
    print("private key:", acct.key.hex())
