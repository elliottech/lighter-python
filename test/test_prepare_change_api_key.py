import ctypes
import json
import unittest
from typing import List, Optional, Tuple
from unittest.mock import AsyncMock, MagicMock, patch

from eth_account import Account
from eth_account.messages import encode_defunct

import lighter.signer_client as signer_client_module
from lighter.signer_client import (
    SignedTxResponse,
    SignerClient,
    create_api_key,
    create_schnorr_api_key,
    get_signer,
)

ETH_PRIVATE_KEY = "0x" + "12345678" * 8
ECDSA_PUBKEY = "0x" + "02" + "ab" * 32
SCHNORR_PUBKEY = "0x" + "cd" * 40


def _make_c_response(
    tx_type: int = 54,
    tx_info: Optional[str] = None,
    tx_hash: Optional[str] = None,
    message_to_sign: Optional[str] = None,
    err: Optional[str] = None,
) -> Tuple[SignedTxResponse, List[ctypes.Array], List[int]]:
    """Build a SignedTxResponse backed by live ctypes buffers and return (resp, buffers, non_null_ptrs)."""
    buffers: List[ctypes.Array] = []
    ptrs: List[int] = []

    def _alloc(value: Optional[str]) -> Optional[int]:
        if value is None:
            return None
        buf = ctypes.create_string_buffer(value.encode("utf-8"))
        buffers.append(buf)
        addr = ctypes.addressof(buf)
        ptrs.append(addr)
        return addr

    resp = SignedTxResponse(
        txType=tx_type,
        txInfo=_alloc(tx_info),
        txHash=_alloc(tx_hash),
        messageToSign=_alloc(message_to_sign),
        err=_alloc(err),
    )
    return resp, buffers, ptrs


class _FakeSigner:
    def __init__(self) -> None:
        self.freed: List[int] = []
        self.ecdsa_calls: List[Tuple[bytes, int, int, int, int]] = []
        self.schnorr_calls: List[Tuple[bytes, int, int, int, int]] = []
        self.ecdsa_response_factory = None
        self.schnorr_response_factory = None
        self.sub_account_response_factory = None

    def Free(self, ptr: int) -> None:
        self.freed.append(ptr)

    def SignChangeECDSAPubKey(self, pubkey, skip_nonce, nonce, api_key_index, account_index):
        self.ecdsa_calls.append((pubkey.value, skip_nonce, nonce, api_key_index, account_index))
        return self.ecdsa_response_factory()

    def SignChangePubKey(self, pubkey, skip_nonce, nonce, api_key_index, account_index):
        self.schnorr_calls.append((pubkey.value, skip_nonce, nonce, api_key_index, account_index))
        return self.schnorr_response_factory()

    def SignCreateSubAccount(self, skip_nonce, nonce, api_key_index, account_index):
        return self.sub_account_response_factory()


def _make_mock_client(fake_signer: _FakeSigner, account_index: int = 42) -> SignerClient:
    client = SignerClient.__new__(SignerClient)
    client.account_index = account_index
    client.signer = fake_signer
    client.tx_api = MagicMock()
    client.tx_api.send_tx = AsyncMock(return_value="ok")
    return client


class TestPrepareChangeApiKeyUnit(unittest.TestCase):
    def test_dispatches_ecdsa_pubkey_variants(self):
        sample_info = json.dumps({"AccountIndex": 42, "ApiKeyIndex": 3, "L1Sig": "", "Nonce": 7})
        sample_msg = "Register Lighter Account\n\npubkey: " + ECDSA_PUBKEY
        variants = [
            ECDSA_PUBKEY,
            "0X" + ECDSA_PUBKEY[2:],
            ECDSA_PUBKEY[2:],
        ]
        for pubkey in variants:
            with self.subTest(pubkey=pubkey):
                fake = _FakeSigner()
                client = _make_mock_client(fake, account_index=42)
                resp, _bufs, ptrs = _make_c_response(
                    tx_type=54,
                    tx_info=sample_info,
                    tx_hash="0xhash",
                    message_to_sign=sample_msg,
                )
                fake.ecdsa_response_factory = lambda r=resp: r

                with patch.object(signer_client_module, "__signer", fake):
                    tx_type, tx_info, tx_hash, msg, err = client.prepare_change_api_key(
                        pubkey,
                        skip_nonce=SignerClient.SKIP_NONCE_ON,
                        nonce=7,
                        api_key_index=3,
                    )

                self.assertIsNone(err)
                self.assertEqual(tx_type, 54)
                self.assertEqual(tx_info, sample_info)
                self.assertEqual(tx_hash, "0xhash")
                self.assertEqual(msg, sample_msg)
                self.assertEqual(
                    fake.ecdsa_calls,
                    [(pubkey.encode("utf-8"), SignerClient.SKIP_NONCE_ON, 7, 3, 42)],
                )
                self.assertEqual(fake.schnorr_calls, [])
                self.assertEqual(sorted(fake.freed), sorted(ptrs))

    def test_dispatches_schnorr_pubkey_and_defaults(self):
        sample_info = json.dumps({"AccountIndex": 9, "ApiKeyIndex": 255, "L1Sig": "", "Nonce": -1})
        sample_msg = "Register Lighter Account\n\npubkey: " + SCHNORR_PUBKEY
        for pubkey in (SCHNORR_PUBKEY, SCHNORR_PUBKEY[2:]):
            with self.subTest(pubkey=pubkey):
                fake = _FakeSigner()
                client = _make_mock_client(fake, account_index=9)
                resp, _bufs, ptrs = _make_c_response(
                    tx_type=8,
                    tx_info=sample_info,
                    tx_hash="0xschnorr",
                    message_to_sign=sample_msg,
                )
                fake.schnorr_response_factory = lambda r=resp: r

                with patch.object(signer_client_module, "__signer", fake):
                    tx_type, tx_info, tx_hash, msg, err = client.prepare_change_api_key(pubkey)

                self.assertIsNone(err)
                self.assertEqual((tx_type, tx_info, tx_hash, msg), (8, sample_info, "0xschnorr", sample_msg))
                self.assertEqual(fake.ecdsa_calls, [])
                self.assertEqual(
                    fake.schnorr_calls,
                    [(
                        pubkey.encode("utf-8"),
                        SignerClient.SKIP_NONCE_OFF,
                        SignerClient.DEFAULT_NONCE,
                        SignerClient.DEFAULT_API_KEY_INDEX,
                        9,
                    )],
                )
                self.assertEqual(sorted(fake.freed), sorted(ptrs))

    def test_error_frees_all_returned_c_strings(self):
        fake = _FakeSigner()
        client = _make_mock_client(fake)
        resp, _bufs, ptrs = _make_c_response(
            tx_type=54,
            tx_info='{"partial": true}',
            tx_hash="partial-hash",
            message_to_sign="partial-msg",
            err="invalid public key",
        )
        fake.ecdsa_response_factory = lambda: resp

        with patch.object(signer_client_module, "__signer", fake):
            result = client.prepare_change_api_key(ECDSA_PUBKEY, nonce=0, api_key_index=3)

        self.assertEqual(result, (None, None, None, None, "invalid public key"))
        self.assertEqual(len(fake.freed), 4)
        self.assertEqual(sorted(fake.freed), sorted(ptrs))

    def test_error_with_only_err_pointer_does_not_free_nulls(self):
        fake = _FakeSigner()
        client = _make_mock_client(fake)
        resp, _bufs, ptrs = _make_c_response(tx_type=0, err="hex string without 0x prefix")
        fake.schnorr_response_factory = lambda: resp

        with patch.object(signer_client_module, "__signer", fake):
            result = client.prepare_change_api_key("not-a-key", nonce=0, api_key_index=3)

        self.assertEqual(result, (None, None, None, None, "hex string without 0x prefix"))
        self.assertEqual(fake.freed, ptrs)
        self.assertEqual(len(fake.freed), 1)

    def test_sign_change_api_key_error_frees_all_four_c_strings(self):
        fake = _FakeSigner()
        client = _make_mock_client(fake)
        resp, _bufs, ptrs = _make_c_response(
            tx_type=54,
            tx_info='{"partial": true}',
            tx_hash="partial-hash",
            message_to_sign="partial-msg",
            err="signing failed",
        )
        fake.ecdsa_response_factory = lambda: resp

        with patch.object(signer_client_module, "__signer", fake):
            result = client.sign_change_api_key(ETH_PRIVATE_KEY, ECDSA_PUBKEY, nonce=0, api_key_index=3)

        self.assertEqual(result, (None, None, None, "signing failed"))
        self.assertEqual(len(fake.freed), 4)
        self.assertEqual(sorted(fake.freed), sorted(ptrs))

    def test_decode_tx_info_frees_message_to_sign_via_shared_helper(self):
        fake = _FakeSigner()
        client = _make_mock_client(fake)
        resp, _bufs, ptrs = _make_c_response(
            tx_type=9,
            tx_info='{"AccountIndex": 42}',
            tx_hash="0xsubhash",
            message_to_sign="unused-l1-msg",
        )
        fake.sub_account_response_factory = lambda: resp

        with patch.object(signer_client_module, "__signer", fake):
            tx_type, tx_info, tx_hash, err = client.sign_create_sub_account(nonce=0, api_key_index=3)

        self.assertIsNone(err)
        self.assertEqual((tx_type, tx_info, tx_hash), (9, '{"AccountIndex": 42}', "0xsubhash"))
        self.assertEqual(len(fake.freed), 3)
        self.assertEqual(sorted(fake.freed), sorted(ptrs))

    def test_prepare_rejects_missing_or_empty_payload_fields(self):
        cases = [
            ("missing_tx_info", None, "0xhash", "msg"),
            ("empty_tx_info", "", "0xhash", "msg"),
            ("missing_tx_hash", '{"L1Sig":""}', None, "msg"),
            ("empty_tx_hash", '{"L1Sig":""}', "", "msg"),
            ("missing_message", '{"L1Sig":""}', "0xhash", None),
            ("empty_message", '{"L1Sig":""}', "0xhash", ""),
        ]
        for label, tx_info, tx_hash, msg in cases:
            with self.subTest(label=label):
                fake = _FakeSigner()
                client = _make_mock_client(fake)
                resp, _bufs, ptrs = _make_c_response(
                    tx_type=54,
                    tx_info=tx_info,
                    tx_hash=tx_hash,
                    message_to_sign=msg,
                )
                fake.ecdsa_response_factory = lambda r=resp: r

                with patch.object(signer_client_module, "__signer", fake):
                    tx_type, out_info, out_hash, out_msg, err = client.prepare_change_api_key(
                        ECDSA_PUBKEY, nonce=0, api_key_index=3
                    )

                self.assertEqual((tx_type, out_info, out_hash, out_msg), (None, None, None, None))
                self.assertIsNotNone(err)
                self.assertEqual(sorted(fake.freed), sorted(ptrs))

    def test_sign_change_api_key_rejects_missing_payload_fields(self):
        for tx_info, msg in [(None, "msg"), ('{"L1Sig":""}', None), ("", "msg"), ('{"L1Sig":""}', "")]:
            fake = _FakeSigner()
            client = _make_mock_client(fake)
            resp, _bufs, ptrs = _make_c_response(
                tx_type=54,
                tx_info=tx_info,
                tx_hash="0xhash",
                message_to_sign=msg,
            )
            fake.ecdsa_response_factory = lambda r=resp: r

            with patch.object(signer_client_module, "__signer", fake):
                tx_type, out_info, out_hash, err = client.sign_change_api_key(
                    ETH_PRIVATE_KEY, ECDSA_PUBKEY, nonce=0, api_key_index=3
                )

            self.assertEqual((tx_type, out_info, out_hash), (None, None, None))
            self.assertIsNotNone(err)
            self.assertEqual(sorted(fake.freed), sorted(ptrs))

    def test_exact_json_parity_with_sign_change_api_key(self):
        cases = [
            (
                "ecdsa",
                ECDSA_PUBKEY,
                54,
                json.dumps({
                    "AccountIndex": 42,
                    "ApiKeyIndex": 3,
                    "PubKey": [2] + [171] * 32,
                    "L1Sig": "",
                    "ExpiredAt": 1798898093822,
                    "Nonce": 5,
                    "Sig": "fake-l2-sig==",
                    "L2TxAttributes": None,
                }),
                "ecdsa-tx-hash",
                (
                    "Register Lighter Account\n\n"
                    f"pubkey: {ECDSA_PUBKEY}\n"
                    "nonce: 0x0000000000000005\n"
                    "account index: 0x000000000000002a\n"
                    "api key index: 0x0000000000000003\n"
                    "expired at: 0x000001a2d6ae8efe\n"
                    "chainId: 0x0000000000000130"
                ),
            ),
            (
                "schnorr",
                SCHNORR_PUBKEY,
                8,
                json.dumps({
                    "AccountIndex": 42,
                    "ApiKeyIndex": 4,
                    "PubKey": [205] * 40,
                    "L1Sig": "",
                    "ExpiredAt": 1798898093823,
                    "Nonce": 6,
                    "Sig": "fake-schnorr-sig==",
                    "L2TxAttributes": None,
                }),
                "schnorr-tx-hash",
                (
                    "Register Lighter Account\n\n"
                    f"pubkey: {SCHNORR_PUBKEY}\n"
                    "nonce: 0x0000000000000006\n"
                    "account index: 0x000000000000002a\n"
                    "api key index: 0x0000000000000004\n"
                    "Only sign this message for a trusted client!"
                ),
            ),
        ]
        acct = Account.from_key(ETH_PRIVATE_KEY)

        for label, pubkey, expected_tx_type, raw_info, raw_hash, raw_msg in cases:
            with self.subTest(scheme=label):
                fake = _FakeSigner()
                client = _make_mock_client(fake, account_index=42)
                keep_alive: List[ctypes.Array] = []

                def _factory(t=expected_tx_type, info=raw_info, h=raw_hash, m=raw_msg):
                    r, bufs, _ = _make_c_response(tx_type=t, tx_info=info, tx_hash=h, message_to_sign=m)
                    keep_alive.extend(bufs)
                    return r

                fake.ecdsa_response_factory = _factory
                fake.schnorr_response_factory = _factory

                with patch.object(signer_client_module, "__signer", fake):
                    prep_type, prep_info, prep_hash, prep_msg, prep_err = client.prepare_change_api_key(
                        pubkey, nonce=5, api_key_index=3
                    )
                    sign_type, sign_info, sign_hash, sign_err = client.sign_change_api_key(
                        ETH_PRIVATE_KEY, pubkey, nonce=5, api_key_index=3
                    )

                self.assertIsNone(prep_err)
                self.assertIsNone(sign_err)

                ext_sig = acct.sign_message(encode_defunct(text=prep_msg)).signature.to_0x_hex()
                tx_obj = json.loads(prep_info)
                tx_obj["L1Sig"] = ext_sig
                assembled_info = json.dumps(tx_obj)

                self.assertEqual(prep_type, sign_type)
                self.assertEqual(prep_hash, sign_hash)
                self.assertEqual(assembled_info, sign_info)
                self.assertEqual(json.loads(assembled_info), json.loads(sign_info))


class TestPrepareChangeApiKeySendFlow(unittest.IsolatedAsyncioTestCase):
    async def test_prepared_tx_with_external_l1_sig_submits_via_send_tx(self):
        fake = _FakeSigner()
        client = _make_mock_client(fake, account_index=42)
        raw_info = json.dumps({"AccountIndex": 42, "ApiKeyIndex": 3, "L1Sig": "", "Nonce": 1})
        raw_msg = "Register Lighter Account\n\npubkey: " + ECDSA_PUBKEY
        resp, _bufs, _ = _make_c_response(
            tx_type=54, tx_info=raw_info, tx_hash="0xtxhash", message_to_sign=raw_msg
        )
        fake.ecdsa_response_factory = lambda: resp

        with patch.object(signer_client_module, "__signer", fake):
            tx_type, tx_info, tx_hash, msg, err = client.prepare_change_api_key(
                ECDSA_PUBKEY, nonce=1, api_key_index=3
            )

        self.assertIsNone(err)
        self.assertEqual(tx_hash, "0xtxhash")

        sig = Account.from_key(ETH_PRIVATE_KEY).sign_message(encode_defunct(text=msg)).signature.to_0x_hex()
        payload = json.loads(tx_info)
        payload["L1Sig"] = sig
        signed_tx_info = json.dumps(payload)

        await client.send_tx(tx_type=tx_type, tx_info=signed_tx_info)
        client.tx_api.send_tx.assert_awaited_once_with(tx_type=54, tx_info=signed_tx_info)


class TestPrepareChangeApiKeyNative(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ecdsa_priv, cls.ecdsa_pub, ecdsa_err = create_api_key()
        assert ecdsa_err is None
        cls.schnorr_priv, cls.schnorr_pub, schnorr_err = create_schnorr_api_key()
        assert schnorr_err is None

        cls.account_index = 4201
        cls.ecdsa_key_index = 3
        cls.schnorr_key_index = 4

        client = SignerClient.__new__(SignerClient)
        client.url = "https://mainnet.zklighter.elliot.ai"
        client.chain_id = 304
        client.account_index = cls.account_index
        client.signer = get_signer()
        client.api_key_dict = {
            cls.ecdsa_key_index: cls.ecdsa_priv,
            cls.schnorr_key_index: cls.schnorr_priv,
        }
        client.validate_api_private_keys(client.api_key_dict)
        client.create_client(cls.ecdsa_key_index)
        client.create_client(cls.schnorr_key_index)
        cls.client = client

    def test_native_ecdsa_prepare_and_external_sign_matches_sign_change_api_key_structure(self):
        acct = Account.from_key(ETH_PRIVATE_KEY)

        tx_type, tx_info, tx_hash, message_to_sign, err = self.client.prepare_change_api_key(
            self.ecdsa_pub,
            nonce=0,
            api_key_index=self.ecdsa_key_index,
        )
        self.assertIsNone(err)
        self.assertEqual(tx_type, 54)
        self.assertTrue(tx_hash)
        self.assertIn("Register Lighter Account", message_to_sign)
        self.assertIn(f"pubkey: {self.ecdsa_pub.lower()}", message_to_sign)
        self.assertIn("expired at:", message_to_sign)
        self.assertIn("chainId: 0x0000000000000130", message_to_sign)

        prepared_obj = json.loads(tx_info)
        self.assertEqual(prepared_obj["L1Sig"], "")
        self.assertEqual(prepared_obj["AccountIndex"], self.account_index)
        self.assertEqual(prepared_obj["ApiKeyIndex"], self.ecdsa_key_index)
        self.assertEqual(prepared_obj["Nonce"], 0)

        l1_sig = acct.sign_message(encode_defunct(text=message_to_sign)).signature.to_0x_hex()
        prepared_obj["L1Sig"] = l1_sig
        recovered = Account.recover_message(encode_defunct(text=message_to_sign), signature=prepared_obj["L1Sig"])
        self.assertEqual(recovered, acct.address)

        ref_type, ref_info, ref_hash, ref_err = self.client.sign_change_api_key(
            ETH_PRIVATE_KEY,
            self.ecdsa_pub,
            nonce=0,
            api_key_index=self.ecdsa_key_index,
        )
        self.assertIsNone(ref_err)
        self.assertEqual(tx_type, ref_type)
        self.assertTrue(ref_hash)
        ref_obj = json.loads(ref_info)
        self.assertEqual(set(prepared_obj.keys()), set(ref_obj.keys()))
        for field in ("AccountIndex", "ApiKeyIndex", "PubKey", "Nonce", "L2TxAttributes"):
            self.assertEqual(prepared_obj[field], ref_obj[field])
        self.assertTrue(ref_obj["L1Sig"].startswith("0x"))
        self.assertEqual(len(prepared_obj["L1Sig"]), len(ref_obj["L1Sig"]))

    def test_native_ecdsa_skip_nonce_on(self):
        tx_type, tx_info, _tx_hash, _msg, err = self.client.prepare_change_api_key(
            self.ecdsa_pub,
            skip_nonce=SignerClient.SKIP_NONCE_ON,
            nonce=0,
            api_key_index=self.ecdsa_key_index,
        )
        self.assertIsNone(err)
        self.assertEqual(tx_type, 54)
        self.assertEqual(json.loads(tx_info)["L2TxAttributes"], {"4": 1})

    def test_native_schnorr_prepare_and_external_sign(self):
        acct = Account.from_key(ETH_PRIVATE_KEY)

        tx_type, tx_info, tx_hash, message_to_sign, err = self.client.prepare_change_api_key(
            self.schnorr_pub,
            nonce=0,
            api_key_index=self.schnorr_key_index,
        )
        self.assertIsNone(err)
        self.assertEqual(tx_type, 8)
        self.assertTrue(tx_hash)
        self.assertIn("Register Lighter Account", message_to_sign)
        self.assertIn(f"pubkey: {self.schnorr_pub.lower()}", message_to_sign)

        prepared_obj = json.loads(tx_info)
        self.assertEqual(prepared_obj["L1Sig"], "")
        self.assertEqual(prepared_obj["AccountIndex"], self.account_index)
        self.assertEqual(prepared_obj["ApiKeyIndex"], self.schnorr_key_index)

        l1_sig = acct.sign_message(encode_defunct(text=message_to_sign)).signature.to_0x_hex()
        recovered = Account.recover_message(encode_defunct(text=message_to_sign), signature=l1_sig)
        self.assertEqual(recovered, acct.address)

        ref_type, ref_info, _ref_hash, ref_err = self.client.sign_change_api_key(
            ETH_PRIVATE_KEY,
            self.schnorr_pub,
            nonce=0,
            api_key_index=self.schnorr_key_index,
        )
        self.assertIsNone(ref_err)
        self.assertEqual(tx_type, ref_type)
        ref_obj = json.loads(ref_info)
        self.assertEqual(set(prepared_obj.keys()), set(ref_obj.keys()))
        for field in ("AccountIndex", "ApiKeyIndex", "PubKey", "Nonce", "L2TxAttributes"):
            self.assertEqual(prepared_obj[field], ref_obj[field])

    def test_native_error_on_missing_0x_prefix(self):
        result = self.client.prepare_change_api_key(
            self.ecdsa_pub[2:],
            nonce=0,
            api_key_index=self.ecdsa_key_index,
        )
        self.assertEqual(result[:4], (None, None, None, None))
        self.assertIn("0x", result[4])


if __name__ == "__main__":
    unittest.main()
