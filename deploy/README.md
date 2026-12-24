# Server deployment notes

- App: `/opt/fairtoll/app` (rsync from the laptop repo), venv `/opt/fairtoll/venv`, env `/opt/fairtoll/.env`, log `/opt/fairtoll/data/fairtoll.sqlite`, service `fairtoll` behind Caddy.
- Keep-alive (Bazaar drops unpaid resources after 30 days): `fairtoll-keepalive.timer` runs `scripts/keepalive.py` on the 1st and 16th, paying each endpoint once at the $0.001 arm from the buyer wallet. One-time setup: copy the buyer key to `/opt/fairtoll/data/buyer_mainnet.key` (owner fairtoll, mode 600), copy the two unit files to `/etc/systemd/system/`, then `systemctl daemon-reload && systemctl enable --now fairtoll-keepalive.timer`. Run once immediately with `systemctl start fairtoll-keepalive.service`; check with `journalctl -u fairtoll-keepalive`.
