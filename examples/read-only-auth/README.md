# Read-Only Tokens

`create_token.py` creates a read-only token (`ro:...`), so you can query account data without your API private keys at runtime.

Set up `examples/api_key_config.json` with `examples/system_setup.py`, then run from the repository root:

```bash
PYTHONPATH=. python3 examples/read-only-auth/create_token.py
```

Pass the token to read endpoints and WebSocket channels that need auth, e.g. `authorization=token`. It can't sign transactions or change account settings.

- The token is only shown once, so store it when you create it.
- Each master account can have up to 10 active tokens, including its sub-accounts' tokens, so reuse them.
- Changing the API key doesn't revoke the token. Use `tokens_revoke` with its `token_id` and a regular auth token, or the [read-only tokens page](https://app.lighter.xyz/read-only-tokens/).

Tokens returned by `create_auth_token_with_expiry` are regular auth tokens, not read-only ones.
