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

## Native wallet container

The `cashu` PyPI package does not build on the workstation's Python 3.14
(`coincurve`). `deploy/cashu-wallet` solves that with a pinned Python 3.12
image:

- base `python:3.12-slim`;
- `cashu==0.16.5` and `marshmallow<4` (newer cashu releases need
  `breez-sdk-spark`, which has no wheel here; marshmallow 4 breaks environs);
- `wallet.py` decodes `cashuA`/`cashuB` with the real library, pins the mint,
  rejects non-sat units and malformed/zero proofs, and checks the proof total
  against the receipt amount;
- `cashu-native-wallet` runs it with `--network none --read-only`, drops all
  capabilities, and forwards `CASHU_TOKEN`/`CASHU_AMOUNT_MSAT`/
  `CASHU_EXPECTED_MINT` through the environment only.

Role `ansible/roles/cashu_wallet` builds the image and installs
`/usr/local/bin/cashu-native-wallet`.

```sh
cd ansible
ansible-playbook -i inventory/cashu.yml playbooks/cashu-wallet.yml
```

Verification on `hermes-nvme` (token from the deployed fake mint):

```text
token_len=274
5000 msat, pin http://127.0.0.1:3338 -> {"ok": true, "amount_msat": 5000}
9000 msat                          -> {"ok": false, "detail": "insufficient: have 5 sat, need 9"}
1000 msat, pin https://mint.example -> {"ok": false, "detail": "mint mismatch: expected https://mint.example"}
```

End-to-end through the control plane with `CommandCashuGateway` pointing at
`cashu-native-wallet`:

```text
receipt_msat=5000
payment_state=settled
payment_mint=http://127.0.0.1:3338
payment_msat=5000
```

This is a real Cashu-library token path, but still parse/amount/mint-pin only:
the fake mint has no NUT-03 swap endpoint, so no proofs are redeemed.

## Nutshell mint + native NUT-03 swap (test-only)

Role `ansible/roles/cashu_mint` deploys Nutshell **0.22.1** (pinned by digest)
with the `FakeWallet` Lightning backend. This is a real Cashu mint: real
cryptography, real NUT-04 issuance and real NUT-03 swaps, with a synthetic
Lightning backend instead of funded sats.

```sh
cd ansible
ansible-playbook -i inventory/cashu.yml playbooks/cashu-mint.yml
```

- container `cashu-mint-nutshell`, `127.0.0.1:3339` only;
- data `/var/lib/tollgate/cashu-mint`;
- mint key `/etc/tollgate/cashu-mint.key`, env file
  `/etc/tollgate/cashu-mint.env`, both mode `0600`;
- `GET /v1/info` advertises NUT-04/NUT-05.

Role `ansible/roles/cashu_wallet` now installs two commands:

- `cashu-native-wallet` — parse/amount/mint-pin only;
- `cashu-native-redeem` — native NUT-03 swap. It keeps its seed and received
  proofs in `/var/lib/tollgate/cashu-wallet` (uid 10001, mode `0700`), reaches
  the loopback mint with `--network host`, and still runs with `--read-only`,
  `--cap-drop ALL`, and the token passed only through the environment.

`redeem.py` handles both `cashuA` and `cashuB`, converts V4 proofs for the
wallet API, pins the mint, checks the token face value, swaps the proofs, and
reports the net received amount.

### Verification

```text
mint: request 1000 sat -> FakeWallet paid -> 1000 sat proofs
native redeem: {"ok": true, "amount_msat": 1000000, "received_msat": 997000,
                "detail": "native NUT-03 swap; received 997 sat"}
replay:        {"ok": false, "detail": "redeem failed: Mint Error:
                proofs already spent (Code: 11001)"}
```

End-to-end through the control plane (receipt 500,000 msat = 500 sat):

```text
payment_state=settled
payment_mint=http://127.0.0.1:3339
payment_msat=500000
detail=native NUT-03 swap; received 997 sat
token_hash_present=true plaintext_token_absent=true
```

The docker-gated integration test is:

```sh
TOLLGATE_DOCKER_TESTS=1 CASHU_TEST_MINT=http://127.0.0.1:3339 \
  pytest tests/test_cashu_mint.py::test_native_nut03_swap_against_a_mint
```

## Real funded Lightning backend (next)

The Nutshell mint currently uses `FakeWallet`. To take real sats, replace only
the backend (LND/CLN/Phoenixd), add TLS and a public mint URL, and fund it. The
native redeem gateway and the control-plane settlement path do not change.

## Safety

- The fake mint is test-only and bound to loopback.
- No real sats, no production invoices.
- Do not expose it publicly.
