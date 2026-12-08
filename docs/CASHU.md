# Cashu test mint and wallet

Status: **test-only infrastructure deployed on `hermes-nvme` (2026-12-08).**
Not for production sats.

## Fake mint

Role `ansible/roles/cashu_fake_mint` deploys the fake mint from
`fips-exit-gate` at pinned commit `6664580` as a Docker container:

- image `tollgate/fake-cashu-mint:6664580`
- container `fake-cashu-mint`, `--restart unless-stopped`
- listener `127.0.0.1:3338` only
- token endpoint `GET /sim/token?amount=N`

```sh
cd ansible
ansible-playbook -i inventory/cashu.yml playbooks/cashu-fake-mint.yml
```

The role also installs `/usr/local/bin/cashu-fake-wallet`, a test double that
decodes the fake `cashuA` token and checks the proof amount. It does not contact
a mint or perform a NUT-03 swap.

## Verification performed

```text
container: fake-cashu-mint Up 127.0.0.1:3338->3338/tcp
token_len=274
wallet 5000 msat -> {"ok": true, "mint": "http://127.0.0.1:3338", "amount_msat": 5000}
wallet 9000 msat -> {"ok": false, "detail": "insufficient: have 5 sat, need 9"}
```

End-to-end with the control plane:

```text
receipt_msat=5000
payment_state=settled
payment_mint=http://127.0.0.1:3338
payment_msat=5000
```

The receipt was created locally, the token came from the deployed fake mint,
and `CommandCashuGateway` invoked the fake wallet. The settlement record was
durable.

## Real mint path (next)

A production mint needs:

- CDK mintd or Nutshell, preferably in Docker/Ansible, with Postgres/SQLite and
  TLS;
- a Lightning backend (LND/CLN/Phoenixd) and sats;
- a wallet CLI that can build here. The `cashu` PyPI package fails on Python
  3.14 building `coincurve`; use Python 3.12/3.13 or a pinned `cdk-cli` binary.

The fake mint proves the deployment shape and the control-plane settlement
path. It does not prove real mint cryptography or funding.

## Safety

- The fake mint is test-only and bound to loopback.
- No real sats, no production invoices.
- Do not expose it publicly.
