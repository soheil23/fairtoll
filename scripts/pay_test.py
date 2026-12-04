"""Call a fairtoll endpoint as a paying x402 client.
Usage: python scripts/pay_test.py <url> <private_key_file>
Needs test USDC on Base Sepolia in the key's wallet (Circle faucet: faucet.circle.com)."""
import asyncio
import sys

import httpx
from eth_account import Account
from x402 import x402Client
from x402.http import x402HTTPClient
from x402.mechanisms.evm import EthAccountSigner
from x402.mechanisms.evm.exact import ExactEvmScheme


async def main(url: str, keyfile: str):
    key = open(keyfile).read().strip()
    signer = EthAccountSigner(Account.from_key(key))
    client = x402Client()
    client.register("eip155:*", ExactEvmScheme(signer=signer))
    http = x402HTTPClient(client)

    async with httpx.AsyncClient(timeout=60) as s:
        r = await s.get(url)
        print("first response:", r.status_code)
        if r.status_code != 402:
            print(r.text[:500]); return
        pr = http.get_payment_required_response(lambda n: r.headers.get(n), r.json() if r.content else None)
        print("quoted:", [(a.network, a.amount) for a in pr.accepts])
        payload = await client.create_payment_payload(pr)
        headers = http.encode_payment_signature_header(payload)
        r2 = await s.get(url, headers=headers)
        print("paid response:", r2.status_code)
        print(r2.text[:400])
        print("settlement header:", r2.headers.get("payment-response") or r2.headers.get("x-payment-response"))


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], sys.argv[2]))
