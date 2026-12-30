import ctypes
from fractions import Fraction
from functools import wraps
import inspect
import json
import platform
import logging
import os
import time
from typing import Dict, List, Optional, Sequence, Union, Tuple, Any

from eth_account import Account
from eth_account.messages import encode_defunct
from pydantic import StrictInt
import lighter
from lighter.configuration import Configuration
from lighter.errors import ValidationError
from lighter.models import TxHash
from lighter import nonce_manager
from lighter.models.resp_send_tx import RespSendTx
from lighter.models.resp_send_tx_batch import RespSendTxBatch
from lighter.models.result_code import ResultCode
from lighter.transactions import CreateOrder, CancelOrder, Withdraw, CreateGroupedOrders

CODE_OK = 200


class ApiKeyResponse(ctypes.Structure):
    _fields_ = [('privateKey', ctypes.c_void_p), ('publicKey', ctypes.c_void_p), ('err', ctypes.c_void_p)]


class CreateOrderTxReq(ctypes.Structure):
    _fields_ = [
        ("MarketIndex", ctypes.c_longlong),
        ("ClientOrderIndex", ctypes.c_longlong),
        ("BaseAmount", ctypes.c_longlong),
        ("Price", ctypes.c_uint32),
        ("IsAsk", ctypes.c_uint8),
        ("Type", ctypes.c_uint8),
        ("TimeInForce", ctypes.c_uint8),
        ("ReduceOnly", ctypes.c_uint8),
        ("TriggerPrice", ctypes.c_uint32),
        ("OrderExpiry", ctypes.c_longlong)
    ]


class BinaryOptionsOperatorCreateMarketTxReq(ctypes.Structure):
    _fields_ = [
        ("MarketSlot", ctypes.c_int16),
        ("StartTimestampMs", ctypes.c_longlong),
        ("EndTimestampMs", ctypes.c_longlong),
        ("SettlementCap", ctypes.c_uint32),
        ("SettlementType", ctypes.c_uint8),
        ("DefaultPrice", ctypes.c_uint32),
        ("TakerFee", ctypes.c_uint32),
        ("MakerFee", ctypes.c_uint32),
        ("MinBaseAmount", ctypes.c_longlong),
        ("MinQuoteAmount", ctypes.c_longlong),
        ("OrderQuoteLimit", ctypes.c_longlong),
        ("OpenInterestLimit", ctypes.c_longlong),
        ("IsFrozen", ctypes.c_uint8),
        ("Symbol", ctypes.c_char_p),
        ("SizeDecimals", ctypes.c_uint8),
        ("PriceDecimals", ctypes.c_uint8),
    ]


class BinaryOptionsOperatorUpdateMarketTxReq(ctypes.Structure):
    _fields_ = [
        ("MarketSlot", ctypes.c_int16),
        ("MarketIndex", ctypes.c_longlong),
        ("StartTimestampMs", ctypes.c_longlong),
        ("EndTimestampMs", ctypes.c_longlong),
        ("TakerFee", ctypes.c_uint32),
        ("MakerFee", ctypes.c_uint32),
        ("MinBaseAmount", ctypes.c_longlong),
        ("MinQuoteAmount", ctypes.c_longlong),
        ("OrderQuoteLimit", ctypes.c_longlong),
        ("OpenInterestLimit", ctypes.c_longlong),
        ("IsFrozen", ctypes.c_uint8),
    ]


class BinaryOptionsOperatorSettleMarketTxReq(ctypes.Structure):
    _fields_ = [
        ("MarketSlot", ctypes.c_int16),
        ("MarketIndex", ctypes.c_longlong),
        ("SettlementPrice", ctypes.c_uint32),
        ("IsRefund", ctypes.c_uint8),
    ]


class SetMMPTxReq(ctypes.Structure):
    _fields_ = [
        ("SystemAssetIndex", ctypes.c_uint16),
        ("WindowMs", ctypes.c_uint32),
        ("FrozenTimeMs", ctypes.c_uint32),
        ("QtyLimit", ctypes.c_longlong),
        ("NetDeltaLimit", ctypes.c_longlong),
        ("AbsDeltaLimit", ctypes.c_longlong),
        ("NetVegaLimit", ctypes.c_longlong),
        ("AbsVegaLimit", ctypes.c_longlong),
    ]


class RFQLegReq(ctypes.Structure):
    _fields_ = [
        ("MarketIndex", ctypes.c_int64),
        ("Size", ctypes.c_int64),
        ("IsAsk", ctypes.c_uint8),
    ]


class SetRFQTxReq(ctypes.Structure):
    _fields_ = [
        ("SystemAssetIndex", ctypes.c_uint16),
        ("HasPerpLeg", ctypes.c_uint8),
        ("PerpLeg", RFQLegReq),
        ("HasSpotLeg", ctypes.c_uint8),
        ("SpotLeg", RFQLegReq),
        ("OptionLegCount", ctypes.c_uint8),
        ("OptionLegs", RFQLegReq * 16),
        ("HasRecipient", ctypes.c_uint8),
        ("RecipientAccountIndex", ctypes.c_int64),
        ("RFQExpiredAt", ctypes.c_int64),
    ]


class SetRFQQuoteTxReq(ctypes.Structure):
    _fields_ = [
        ("RFQIndex", ctypes.c_int64),
        ("HasBid", ctypes.c_uint8),
        ("BidAmount", ctypes.c_int64),
        ("BidExpiredAt", ctypes.c_int64),
        ("HasAsk", ctypes.c_uint8),
        ("AskAmount", ctypes.c_int64),
        ("AskExpiredAt", ctypes.c_int64),
    ]


class ExecuteRFQTxReq(ctypes.Structure):
    _fields_ = [
        ("RFQIndex", ctypes.c_int64),
        ("IsAsk", ctypes.c_uint8),
        ("HasLimit", ctypes.c_uint8),
        ("LimitAmount", ctypes.c_int64),
    ]


def _to_rfq_leg(leg: Union[RFQLegReq, Dict[str, Any]]) -> RFQLegReq:
    if isinstance(leg, RFQLegReq):
        return leg
    return RFQLegReq(
        MarketIndex=int(leg["market_index"]),
        Size=int(leg["size"]),
        IsAsk=int(bool(leg.get("is_ask", False))),
    )


class StrOrErr(ctypes.Structure):
    _fields_ = [('str', ctypes.c_void_p), ('err', ctypes.c_void_p)]


class SignedTxResponse(ctypes.Structure):
    _fields_ = [
        ('txType', ctypes.c_uint8),
        ('txInfo', ctypes.c_void_p),
        ('txHash', ctypes.c_void_p),
        ('messageToSign', ctypes.c_void_p),
        ('err', ctypes.c_void_p),
    ]


__signer = None


def __get_shared_library():
    is_linux = platform.system() == "Linux"
    is_mac = platform.system() == "Darwin"
    is_windows = platform.system() == "Windows"
    is_x64 = platform.machine().lower() in ("amd64", "x86_64")
    is_arm = platform.machine().lower() in ("arm64", "aarch64")

    current_file_directory = os.path.dirname(os.path.abspath(__file__))
    path_to_signer_folders = os.path.join(current_file_directory, "signers")

    if is_arm and is_mac:
        return ctypes.CDLL(os.path.join(path_to_signer_folders, "lighter-signer-darwin-arm64.dylib"))
    elif is_x64 and is_mac:
        return ctypes.CDLL(os.path.join(path_to_signer_folders, "lighter-signer-darwin-amd64.dylib"))
    elif is_linux and is_x64:
        return ctypes.CDLL(os.path.join(path_to_signer_folders, "lighter-signer-linux-amd64.so"))
    elif is_linux and is_arm:
        return ctypes.CDLL(os.path.join(path_to_signer_folders, "lighter-signer-linux-arm64.so"))
    elif is_windows and is_x64:
        return ctypes.CDLL(os.path.join(path_to_signer_folders, "lighter-signer-windows-amd64.dll"))
    else:
        raise Exception(
            f"Unsupported platform/architecture: {platform.system()}/{platform.machine()}. "
            "Currently supported: Linux(x86_64/arm64), macOS(arm64/x86_64), and Windows(x86_64)."
        )


def decode_and_free(ptr: Any) -> Optional[str]:
    if not ptr:
        return None
    try:
        # Read the string from the pointer
        c_str = ctypes.cast(ptr, ctypes.c_char_p).value
        if c_str is not None:
            return c_str.decode('utf-8')
        return None
    finally:
        # Free the memory using the signer's own Free function to ensure
        # the same C runtime that allocated the memory also frees it.
        # This is critical on Windows where different CRTs have separate heaps.
        __signer.Free(ptr)


def __populate_shared_library_functions(signer):
    signer.GenerateAPIKey.argtypes = []
    signer.GenerateAPIKey.restype = ApiKeyResponse

    signer.GenerateSchnorrAPIKey.argtypes = []
    signer.GenerateSchnorrAPIKey.restype = ApiKeyResponse

    signer.CreateClient.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_int, ctypes.c_longlong]
    signer.CreateClient.restype = ctypes.c_void_p

    signer.CheckClient.argtypes = [ctypes.c_int, ctypes.c_longlong]
    signer.CheckClient.restype = ctypes.c_void_p

    signer.SignChangePubKey.argtypes = [ctypes.c_char_p, ctypes.c_uint8, ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong]
    signer.SignChangePubKey.restype = SignedTxResponse

    signer.SignChangeECDSAPubKey.argtypes = [ctypes.c_char_p, ctypes.c_uint8, ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong]
    signer.SignChangeECDSAPubKey.restype = SignedTxResponse

    signer.SignCreateOrder.argtypes = [ctypes.c_longlong, ctypes.c_longlong, ctypes.c_longlong, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                            ctypes.c_int, ctypes.c_int, ctypes.c_longlong, ctypes.c_longlong, ctypes.c_int, ctypes.c_int, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong]
    signer.SignCreateOrder.restype = SignedTxResponse

    signer.SignCreateGroupedOrders.argtypes = [ctypes.c_uint8, ctypes.POINTER(CreateOrderTxReq), ctypes.c_int, ctypes.c_longlong, ctypes.c_int, ctypes.c_int, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong]
    signer.SignCreateGroupedOrders.restype = SignedTxResponse

    signer.SignCancelOrder.argtypes = [ctypes.c_longlong, ctypes.c_longlong, ctypes.c_uint8, ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong]
    signer.SignCancelOrder.restype = SignedTxResponse

    signer.SignWithdraw.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_longlong, ctypes.c_uint8, ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong]
    signer.SignWithdraw.restype = SignedTxResponse

    signer.SignCreateSubAccount.argtypes = [ctypes.c_uint8, ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong]
    signer.SignCreateSubAccount.restype = SignedTxResponse

    signer.SignCancelAllOrders.argtypes = [ctypes.c_int, ctypes.c_longlong, ctypes.c_longlong, ctypes.c_uint8, ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong]
    signer.SignCancelAllOrders.restype = SignedTxResponse

    signer.SignModifyOrder.argtypes = [ctypes.c_longlong, ctypes.c_longlong, ctypes.c_longlong, ctypes.c_longlong, ctypes.c_longlong, ctypes.c_longlong, ctypes.c_int, ctypes.c_int, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_longlong, ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong]
    signer.SignModifyOrder.restype = SignedTxResponse

    signer.SignTransfer.argtypes = [ctypes.c_longlong, ctypes.c_int16, ctypes.c_int8, ctypes.c_int8, ctypes.c_longlong, ctypes.c_longlong, ctypes.c_char_p, ctypes.c_uint8, ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong]
    signer.SignTransfer.restype = SignedTxResponse

    signer.SignCreatePublicPool.argtypes = [ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong, ctypes.c_uint8, ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong]
    signer.SignCreatePublicPool.restype = SignedTxResponse

    signer.SignUpdatePublicPool.argtypes = [ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong, ctypes.c_int, ctypes.c_uint8, ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong]
    signer.SignUpdatePublicPool.restype = SignedTxResponse

    signer.SignMintShares.argtypes = [ctypes.c_longlong, ctypes.c_longlong, ctypes.c_uint8, ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong]
    signer.SignMintShares.restype = SignedTxResponse

    signer.SignBurnShares.argtypes = [ctypes.c_longlong, ctypes.c_longlong, ctypes.c_uint8, ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong]
    signer.SignBurnShares.restype = SignedTxResponse

    signer.SignStakeAssets.argtypes = [ctypes.c_longlong, ctypes.c_longlong, ctypes.c_uint8, ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong]
    signer.SignStakeAssets.restype = SignedTxResponse

    signer.SignUnstakeAssets.argtypes = [ctypes.c_longlong, ctypes.c_longlong, ctypes.c_uint8, ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong]
    signer.SignUnstakeAssets.restype = SignedTxResponse

    signer.SignUpdateLeverage.argtypes = [ctypes.c_longlong, ctypes.c_int, ctypes.c_int, ctypes.c_uint8, ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong]
    signer.SignUpdateLeverage.restype = SignedTxResponse

    signer.CreateAuthToken.argtypes = [ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong]
    signer.CreateAuthToken.restype = StrOrErr

    # Note: SwitchAPIKey is no longer exported in the new binary
    # All functions now take api_key_index directly, so switching is handled via parameters

    signer.SignUpdateMargin.argtypes = [ctypes.c_longlong, ctypes.c_longlong, ctypes.c_int, ctypes.c_uint8, ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong]
    signer.SignUpdateMargin.restype = SignedTxResponse

    signer.SignApproveIntegrator.argtypes = [ctypes.c_longlong, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_longlong, ctypes.c_uint8, ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong]
    signer.SignApproveIntegrator.restype = SignedTxResponse

    signer.SignUpdateAccountConfig.argtypes = [ctypes.c_uint8, ctypes.c_uint8, ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong]
    signer.SignUpdateAccountConfig.restype = SignedTxResponse

    signer.SignUpdateAccountAssetConfig.argtypes = [ctypes.c_int16, ctypes.c_uint8, ctypes.c_uint8,  ctypes.c_longlong,  ctypes.c_int, ctypes.c_longlong]
    signer.SignUpdateAccountAssetConfig.restype = SignedTxResponse


    signer.SignBinaryOptionsOperatorCreateMarket.argtypes = [ctypes.POINTER(BinaryOptionsOperatorCreateMarketTxReq), ctypes.c_uint8, ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong]
    signer.SignBinaryOptionsOperatorCreateMarket.restype = SignedTxResponse

    signer.SignBinaryOptionsOperatorUpdateMarket.argtypes = [ctypes.POINTER(BinaryOptionsOperatorUpdateMarketTxReq), ctypes.c_uint8, ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong]
    signer.SignBinaryOptionsOperatorUpdateMarket.restype = SignedTxResponse

    signer.SignBinaryOptionsOperatorSettleMarket.argtypes = [ctypes.POINTER(BinaryOptionsOperatorSettleMarketTxReq), ctypes.c_uint8, ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong]
    signer.SignBinaryOptionsOperatorSettleMarket.restype = SignedTxResponse

    signer.SignSetMMP.argtypes = [ctypes.POINTER(SetMMPTxReq), ctypes.c_uint8, ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong]
    signer.SignSetMMP.restype = SignedTxResponse

    signer.SignResetMMP.argtypes = [ctypes.c_uint16, ctypes.c_uint8, ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong]
    signer.SignResetMMP.restype = SignedTxResponse

    signer.SignSetRFQ.argtypes = [ctypes.POINTER(SetRFQTxReq), ctypes.c_uint8, ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong]
    signer.SignSetRFQ.restype = SignedTxResponse

    signer.SignSetRFQQuote.argtypes = [ctypes.POINTER(SetRFQQuoteTxReq), ctypes.c_uint8, ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong]
    signer.SignSetRFQQuote.restype = SignedTxResponse

    signer.SignExecuteRFQ.argtypes = [ctypes.POINTER(ExecuteRFQTxReq), ctypes.c_uint8, ctypes.c_longlong, ctypes.c_int, ctypes.c_longlong]
    signer.SignExecuteRFQ.restype = SignedTxResponse

    signer.Free.argtypes = [ctypes.c_void_p]
    signer.Free.restype = None


def get_signer():
    # check if singleton exists already
    global __signer
    if __signer is not None:
        return __signer

    # create shared library & populate methods
    __signer = __get_shared_library()
    __populate_shared_library_functions(__signer)
    return __signer


# secp256k1 ECDSA api key: 32-byte private key, 33-byte compressed public key. Register it with
# change_api_key; the signer picks the scheme from the key length.
def create_api_key():
    result = lighter.signer_client.get_signer().GenerateAPIKey()
    private_key_str = decode_and_free(result.privateKey)
    public_key_str = decode_and_free(result.publicKey)
    error = decode_and_free(result.err)
    return private_key_str, public_key_str, error


# Legacy Schnorr api key: 40-byte private and public keys.
def create_schnorr_api_key():
    result = lighter.signer_client.get_signer().GenerateSchnorrAPIKey()
    private_key_str = decode_and_free(result.privateKey)
    public_key_str = decode_and_free(result.publicKey)
    error = decode_and_free(result.err)
    return private_key_str, public_key_str, error


def trim_exc(exception_body: str):
    return exception_body.strip().split("\n")[-1]


def _strip_0x(value: str) -> str:
    return value[2:] if value[:2].lower() == "0x" else value


def _restriction_hex(value: int) -> str:
    return f"0x{value:016x}"


def api_key_restrictions_json(values) -> str:
    return json.dumps(list(values), separators=(",", ":"))


def build_api_key_restrictions_message(
        account_index: int,
        api_key_index: int,
        public_key: str,
        market_ids: str,
        series: str,
        allowed_ips: str,
        valid_until: int,
        timestamp: int,
        chain_id: int,
) -> str:
    """The message the account's L1 wallet personal_signs for setApiKeyRestrictions.

    market_ids, series and allowed_ips must be the exact JSON strings sent in the request.
    """
    return (
        "Set API Key Restrictions\n\n"
        f"account index: {_restriction_hex(account_index)}\n"
        f"api key index: {_restriction_hex(api_key_index)}\n"
        f"pubkey: 0x{_strip_0x(public_key).lower()}\n"
        f"market ids: {market_ids}\n"
        f"series: {series}\n"
        f"allowed ips: {allowed_ips}\n"
        f"valid until: {_restriction_hex(valid_until)}\n"
        f"timestamp: {_restriction_hex(timestamp)}\n"
        f"chainId: {_restriction_hex(chain_id)}\n"
        "Only sign this message for a trusted client!"
    )


def process_api_key_and_nonce(func):
    @wraps(func)
    async def wrapper(self, *args, **kwargs):
        # Get the signature
        sig = inspect.signature(func)

        # Bind args and kwargs to the function's signature
        bound_args = sig.bind(self, *args, **kwargs)
        bound_args.apply_defaults()
        # Extract api_key_index and nonce from kwargs or use defaults
        api_key_index = bound_args.arguments.get("api_key_index", 255)
        nonce = bound_args.arguments.get("nonce", -1)
        partial_arguments = {k: v for k, v in bound_args.arguments.items() if k not in ("self", "nonce", "api_key_index")}

        if not (api_key_index == 255 and nonce == -1):
            # The caller manages nonces explicitly; the nonce manager is not involved.
            try:
                return await func(self, **partial_arguments, nonce=nonce, api_key_index=api_key_index)
            except lighter.exceptions.BadRequestException as e:
                return None, None, trim_exc(str(e))

        # Pick the key outside the lock so concurrent calls spread across keys,
        # then hold the key's lock through the send so transactions on the same
        # key reach the sequencer in nonce order.
        api_key_index = self.nonce_manager.rotate_key()
        ret: TxHash
        async with self.nonce_manager.lock(api_key_index):
            _, nonce = await self.nonce_manager.async_next_nonce(api_key_index)
            try:
                created_tx, ret, err = await func(self, **partial_arguments, nonce=nonce, api_key_index=api_key_index)
                if (ret is None and err) or (ret and ret.code != CODE_OK):
                    self.nonce_manager.acknowledge_failure(api_key_index)
            except lighter.exceptions.BadRequestException as e:
                if "invalid nonce" in str(e):
                    await self.nonce_manager.async_hard_refresh_nonce(api_key_index)
                else:
                    self.nonce_manager.acknowledge_failure(api_key_index)
                return None, None, trim_exc(str(e))

        return created_tx, ret, err

    return wrapper


class SignerClient:
    DEFAULT_NONCE = -1
    DEFAULT_API_KEY_INDEX = 255
    
    SKIP_NONCE_OFF = 0
    SKIP_NONCE_ON = 1

    ETH_TICKER_SCALE = 1e8
    USDC_TICKER_SCALE = 1e6
    LIT_TICKER_SCALE = 1e8
    LINK_TICKER_SCALE = 1e8
    UNI_TICKER_SCALE = 1e8
    AAVE_TICKER_SCALE = 1e8
    SKY_TICKER_SCALE = 1e8
    LDO_TICKER_SCALE = 1e8

    ORDER_TYPE_LIMIT = 0
    ORDER_TYPE_MARKET = 1
    ORDER_TYPE_STOP_LOSS = 2
    ORDER_TYPE_STOP_LOSS_LIMIT = 3
    ORDER_TYPE_TAKE_PROFIT = 4
    ORDER_TYPE_TAKE_PROFIT_LIMIT = 5
    ORDER_TYPE_TWAP = 6

    ORDER_TIME_IN_FORCE_IMMEDIATE_OR_CANCEL = 0
    ORDER_TIME_IN_FORCE_GOOD_TILL_TIME = 1
    ORDER_TIME_IN_FORCE_POST_ONLY = 2

    CANCEL_ALL_TIF_IMMEDIATE = 0
    CANCEL_ALL_TIF_SCHEDULED = 1
    CANCEL_ALL_TIF_ABORT = 2

    BINARY_OPTIONS_SETTLEMENT_TYPE_DISCRETE = 0
    BINARY_OPTIONS_SETTLEMENT_TYPE_CONTINUOUS = 1

    NIL_TRIGGER_PRICE = 0
    DEFAULT_28_DAY_ORDER_EXPIRY = -1
    DEFAULT_IOC_EXPIRY = 0
    DEFAULT_10_MIN_AUTH_EXPIRY = -1
    MINUTE = 60

    CROSS_MARGIN_MODE = 0
    ISOLATED_MARGIN_MODE = 1

    ASSET_MARGIN_MODE_DISABLED = 0
    ASSET_MARGIN_MODE_ENABLED = 1

    ACCOUNT_TRADING_MODE_CROSS = 0
    ACCOUNT_TRADING_MODE_UNIFIED = 1
    ACCOUNT_TRADING_MODE_UNIFIED_PORTFOLIO = 2

    ISOLATED_MARGIN_REMOVE_COLLATERAL = 0
    ISOLATED_MARGIN_ADD_COLLATERAL = 1

    GROUPING_TYPE_ONE_TRIGGERS_THE_OTHER = 1
    GROUPING_TYPE_ONE_CANCELS_THE_OTHER = 2
    GROUPING_TYPE_ONE_TRIGGERS_A_ONE_CANCELS_THE_OTHER = 3

    SELF_TRADE_BEHAVIOR_EXPIRE_MAKER = 0
    SELF_TRADE_BEHAVIOR_EXPIRE_TAKER = 1
    SELF_TRADE_BEHAVIOR_EXPIRE_BOTH = 2
    SELF_TRADE_BEHAVIOR_REDUCE = 3

    SELF_TRADE_EQUALITY_ACCOUNT_INDEX = 0
    SELF_TRADE_EQUALITY_MASTER_ACCOUNT_INDEX = 1

    NIL_MARKET_INDEX = 255
    NIL_SYSTEM_ASSET_INDEX = 0
    NIL_ACCOUNT_INDEX = (1 << 48) - 1
    RFQ_MAX_OPTIONS_LEGS = 16

    TX_TYPE_SET_RFQ = 64
    TX_TYPE_SET_RFQ_QUOTE = 65
    TX_TYPE_EXECUTE_RFQ = 66

    NIL_ORDER_VERSION = 0

    ROUTE_PERP = 0
    ROUTE_SPOT = 1

    ASSET_ID_ETH = 1
    ASSET_ID_LIT = 2
    ASSET_ID_USDC = 3
    ASSET_ID_LINK = 5
    ASSET_ID_UNI = 6
    ASSET_ID_AAVE = 7
    ASSET_ID_SKY = 8
    ASSET_ID_LDO = 9

    ASSET_TO_TICKER_SCALE = {
        ASSET_ID_ETH: ETH_TICKER_SCALE,
        ASSET_ID_LIT: LIT_TICKER_SCALE,
        ASSET_ID_USDC: USDC_TICKER_SCALE,
        ASSET_ID_LINK: LINK_TICKER_SCALE,
        ASSET_ID_UNI: UNI_TICKER_SCALE,
        ASSET_ID_AAVE: AAVE_TICKER_SCALE,
        ASSET_ID_SKY: SKY_TICKER_SCALE,
        ASSET_ID_LDO: LDO_TICKER_SCALE,
    }

    def __init__(
            self,
            url,
            account_index,
            api_private_keys: Dict[int, str],
            nonce_management_type=nonce_manager.NonceManagerType.OPTIMISTIC,
            chain_id: Optional[int] = None,
    ):
        self.url = url
        self.chain_id = chain_id if chain_id is not None else (
            304 if ("mainnet.zklighter" in self.url) else
            300 if ("testnet.zklighter" in self.url) else
            300 if ("api.testnet.lighter" in self.url) else
            300 if ("api.devnet.lighter" in self.url) else
            466324 if ("api.rh.lighter" in self.url) else
            300 if ("api.rh-testnet.lighter" in self.url) else
            304
        )
        self.validate_api_private_keys(api_private_keys)
        self.api_key_dict = api_private_keys
        self.account_index = account_index
        self.signer = get_signer()
        self.api_client = lighter.ApiClient(configuration=Configuration(host=url))
        self.tx_api = lighter.TransactionApi(self.api_client)
        self.order_api = lighter.OrderApi(self.api_client)

        self.nonce_manager = nonce_manager.nonce_manager_factory(
            nonce_manager_type=nonce_management_type,
            account_index=account_index,
            api_client=self.api_client,
            api_keys_list=list(api_private_keys.keys()),
        )
        for api_key_index in api_private_keys.keys():
            self.create_client(api_key_index)

    # === signer helpers ===
    @staticmethod
    def __decode_tx_info(result: SignedTxResponse) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:

        err_str = decode_and_free(result.err)
        tx_info_str = decode_and_free(result.txInfo)
        tx_hash_str = decode_and_free(result.txHash)
        decode_and_free(result.messageToSign)

        if err_str:
            return None, None, None, err_str

        return result.txType, tx_info_str, tx_hash_str, None

    @staticmethod
    def __decode_and_sign_tx_info(eth_private_key: str, result: SignedTxResponse) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        err_str = decode_and_free(result.err)
        tx_info_str = decode_and_free(result.txInfo)
        tx_hash_str = decode_and_free(result.txHash)
        msg_to_sign_str = decode_and_free(result.messageToSign)

        if err_str:
            return None, None, None, err_str

        tx_type = result.txType

        acct = Account.from_key(eth_private_key)
        message = encode_defunct(text=msg_to_sign_str)
        signature = acct.sign_message(message)

        tx_info = json.loads(tx_info_str)
        tx_info['L1Sig'] = signature.signature.to_0x_hex()
        return tx_type, json.dumps(tx_info), tx_hash_str, None

    def validate_api_private_keys(self, private_keys: Dict[int, str]):
        if len(private_keys) == 0:
            raise ValidationError("No API keys provided")

        # trim 0x
        for api_key_index, private_key in private_keys.items():
            if private_key.startswith("0x"):
                private_keys[api_key_index] = private_key[2:]

    def create_client(self, api_key_index):
        err_ptr = self.signer.CreateClient(
            self.url.encode('utf-8'),
            self.api_key_dict[api_key_index].encode('utf-8'),
            self.chain_id,
            api_key_index,
            self.account_index,
        )
        err = decode_and_free(err_ptr)
        if err is not None:
            raise Exception(err)

    def __signer_check_client(
            self,
            api_key_index: int,
            account_index: int,
    ) -> Optional[str]:
        err_ptr = self.signer.CheckClient(api_key_index, account_index)
        return decode_and_free(err_ptr)

    # check_client verifies that the given API key associated with (api_key_index, account_index) matches the one on Lighter
    def check_client(self):
        for api_key in self.api_key_dict.keys():
            err = self.__signer_check_client(api_key, self.account_index)
            if err is not None:
                return err + f" on api key {api_key}"
        return None

    @staticmethod
    def create_api_key(self):
        return create_api_key()

    @staticmethod
    def create_schnorr_api_key(self):
        return create_schnorr_api_key()

    def create_auth_token_with_expiry(self, deadline: int = DEFAULT_10_MIN_AUTH_EXPIRY, *, timestamp: int = None, api_key_index: int = DEFAULT_API_KEY_INDEX):
        if deadline == SignerClient.DEFAULT_10_MIN_AUTH_EXPIRY:
            deadline = 10 * SignerClient.MINUTE
        if timestamp is None:
            timestamp = int(time.time())

        result = self.signer.CreateAuthToken(deadline + timestamp, api_key_index, self.account_index)

        auth = decode_and_free(result.str)
        error = decode_and_free(result.err)
        return auth, error

    # 33-byte (66 hex) public keys are ECDSA and register via SignChangeECDSAPubKey (tx type 54); 40-byte ones are Schnorr
    def sign_change_api_key(self, eth_private_key: str, new_pubkey: str, skip_nonce: int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        is_ecdsa = len(new_pubkey[2:] if new_pubkey.lower().startswith("0x") else new_pubkey) == 66
        sign = self.signer.SignChangeECDSAPubKey if is_ecdsa else self.signer.SignChangePubKey
        return self.__decode_and_sign_tx_info(eth_private_key, sign(
            ctypes.c_char_p(new_pubkey.encode("utf-8")),
            skip_nonce,
            nonce,
            api_key_index,
            self.account_index
        ))

    async def change_api_key(self, eth_private_key: str, new_pubkey: str, skip_nonce: int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX):
        tx_type, tx_info, tx_hash, error = self.sign_change_api_key(eth_private_key, new_pubkey, skip_nonce, nonce, api_key_index)
        if error is not None:
            return None, error

        logging.debug(f"Change Pub Key TxHash: {tx_hash} TxInfo: {tx_info}")
        api_response = await self.send_tx(tx_type=tx_type, tx_info=tx_info)
        logging.debug(f"Change Pub Key Send. TxResponse: {api_response}")
        return api_response, None

    async def set_api_key_restrictions(
            self,
            eth_private_key: str,
            api_key_index: int,
            market_ids: Optional[List[int]] = None,
            series: Optional[List[Dict[str, Any]]] = None,
            allowed_ips: Optional[List[str]] = None,
            valid_until: int = 0,
            public_key: Optional[str] = None,
            timestamp: Optional[int] = None,
    ) -> Union[Tuple[ResultCode, None], Tuple[None, str]]:
        """Replace all restrictions on an API key, signed by the account's L1 wallet.

        market_ids and series form the market whitelist (empty allows all markets). series entries are
        {"creator_account_index": int, "tag": str}. allowed_ips lists individual IPv4/IPv6 addresses (empty
        allows any IP). valid_until is unix seconds, at most 180 days ahead; 0 means no expiry.
        Call with only eth_private_key and api_key_index to clear all restrictions.
        public_key defaults to the key's current public key, fetched from the API.
        """
        account_api = lighter.AccountApi(self.api_client)
        try:
            if public_key is None:
                keys = await account_api.apikeys(account_index=self.account_index, api_key_index=api_key_index)
                if not keys.api_keys:
                    return None, f"api key {api_key_index} not found for account {self.account_index}"
                public_key = keys.api_keys[0].public_key
            public_key = _strip_0x(public_key).lower()
            timestamp = int(time.time()) if timestamp is None else timestamp
            market_ids_str = api_key_restrictions_json(market_ids or [])
            series_str = api_key_restrictions_json(series or [])
            allowed_ips_str = api_key_restrictions_json(allowed_ips or [])

            message = build_api_key_restrictions_message(
                self.account_index, api_key_index, public_key, market_ids_str, series_str, allowed_ips_str,
                valid_until, timestamp, self.chain_id,
            )
            signature = Account.from_key(eth_private_key).sign_message(encode_defunct(text=message))

            api_response = await account_api.set_api_key_restrictions(
                account_index=self.account_index,
                api_key_index=api_key_index,
                public_key=public_key,
                market_ids=market_ids_str,
                series=series_str,
                allowed_ips=allowed_ips_str,
                valid_until=valid_until,
                timestamp=timestamp,
                signature=signature.signature.to_0x_hex(),
            )
        except Exception as e:
            return None, trim_exc(str(e))
        return api_response, None

    def sign_create_order(
            self,
            market_index,
            client_order_index,
            base_amount,
            price,
            is_ask,
            order_type,
            time_in_force,
            reduce_only=False,
            trigger_price=NIL_TRIGGER_PRICE,
            order_expiry=DEFAULT_28_DAY_ORDER_EXPIRY,
            *,
            integrator_account_index: int = 0,
            integrator_taker_fee: int = 0,
            integrator_maker_fee: int = 0,
            self_trade_behavior_mode: int = 0,
            self_trade_equality_mode: int = 0,
            is_mmp: bool = False,
            skip_nonce: int = SKIP_NONCE_OFF,
            nonce: int = DEFAULT_NONCE,
            api_key_index: int = DEFAULT_API_KEY_INDEX
    ) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        return self.__decode_tx_info(self.signer.SignCreateOrder(
            market_index,
            client_order_index,
            base_amount,
            price,
            int(is_ask),
            order_type,
            time_in_force,
            reduce_only,
            trigger_price,
            order_expiry,
            integrator_account_index,
            integrator_taker_fee,
            integrator_maker_fee,
            self_trade_behavior_mode,
            self_trade_equality_mode,
            int(is_mmp),
            skip_nonce,
            nonce,
            api_key_index,
            self.account_index,
        ))

    def sign_create_grouped_orders(
            self,
            grouping_type: int,
            orders: List[CreateOrderTxReq],
            integrator_account_index: int = 0,
            integrator_taker_fee: int = 0,
            integrator_maker_fee: int = 0,
            self_trade_behavior_mode: int = 0,
            self_trade_equality_mode: int = 0,
            skip_nonce: int = SKIP_NONCE_OFF,
            nonce: int = DEFAULT_NONCE,
            api_key_index=DEFAULT_API_KEY_INDEX
    ) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        arr_type = CreateOrderTxReq * len(orders)
        orders_arr = arr_type(*orders)

        return self.__decode_tx_info(self.signer.SignCreateGroupedOrders(
            grouping_type, orders_arr, len(orders), integrator_account_index, integrator_taker_fee, integrator_maker_fee, self_trade_behavior_mode, self_trade_equality_mode, skip_nonce, nonce, api_key_index, self.account_index
        ))

    def sign_cancel_order(self, market_index: int, order_index: int, skip_nonce: int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        return self.__decode_tx_info(self.signer.SignCancelOrder(market_index, order_index, skip_nonce, nonce, api_key_index, self.account_index))

    def sign_withdraw(self, asset_index: int, route_type: int, amount: int, skip_nonce: int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        return self.__decode_tx_info(self.signer.SignWithdraw(asset_index, route_type, amount, skip_nonce, nonce, api_key_index, self.account_index))

    def sign_create_sub_account(self, skip_nonce: int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        return self.__decode_tx_info(self.signer.SignCreateSubAccount(skip_nonce, nonce, api_key_index, self.account_index))

    def sign_cancel_all_orders(self, time_in_force: int, timestamp_ms: int, cancel_all_market_index: int = NIL_MARKET_INDEX, skip_nonce: int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        return self.__decode_tx_info(self.signer.SignCancelAllOrders(time_in_force, timestamp_ms, cancel_all_market_index, skip_nonce, nonce, api_key_index, self.account_index))

    def sign_modify_order(
            self,
            market_index: int,
            order_index: int,
            base_amount: int,
            price: int,
            trigger_price: int = NIL_TRIGGER_PRICE,
            *,
            integrator_account_index: int = 0,
            integrator_taker_fee: int = 0,
            integrator_maker_fee: int = 0,
            self_trade_behavior_mode: int = 0,
            self_trade_equality_mode: int = 0,
            order_version: int = NIL_ORDER_VERSION,
            skip_nonce: int = SKIP_NONCE_OFF,
            nonce: int = DEFAULT_NONCE,
            api_key_index: int = DEFAULT_API_KEY_INDEX
    ) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        return self.__decode_tx_info(self.signer.SignModifyOrder(market_index, order_index, base_amount, price, trigger_price, integrator_account_index, integrator_taker_fee, integrator_maker_fee, self_trade_behavior_mode, self_trade_equality_mode, skip_nonce, nonce, order_version, api_key_index, self.account_index))

    def sign_approve_integrator(
            self,
            eth_private_key: Optional[str],
            integrator_account_index: int,
            max_perps_taker_fee: int,
            max_perps_maker_fee: int,
            max_spot_taker_fee: int,
            max_spot_maker_fee: int,
            approval_expiry: int,
            skip_nonce: int = SKIP_NONCE_OFF,
            nonce: int = DEFAULT_NONCE,
            api_key_index: int = DEFAULT_API_KEY_INDEX
    ) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        res = self.signer.SignApproveIntegrator(
            integrator_account_index,
            max_perps_taker_fee,
            max_perps_maker_fee,
            max_spot_taker_fee,
            max_spot_maker_fee,
            approval_expiry,
            skip_nonce,
            nonce,
            api_key_index,
            self.account_index
        )
        if eth_private_key is None:
            return self.__decode_tx_info(res)
        return self.__decode_and_sign_tx_info(eth_private_key, res)

    def sign_approve_integrator_same_master_account(
            self,
            integrator_account_index: int,
            max_perps_taker_fee: int,
            max_perps_maker_fee: int,
            max_spot_taker_fee: int,
            max_spot_maker_fee: int,
            approval_expiry: int,
            skip_nonce: int = SKIP_NONCE_OFF,
            nonce: int = DEFAULT_NONCE,
            api_key_index: int = DEFAULT_API_KEY_INDEX
    ) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        res = self.signer.SignApproveIntegrator(
            integrator_account_index,
            max_perps_taker_fee,
            max_perps_maker_fee,
            max_spot_taker_fee,
            max_spot_maker_fee,
            approval_expiry,
            skip_nonce,
            nonce,
            api_key_index,
            self.account_index
        )
        return self.__decode_tx_info(res)

    def sign_transfer(self, eth_private_key: str, to_account_index: int, asset_id: int, route_from: int, route_to: int, usdc_amount: int, fee: int, memo: str, skip_nonce: int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        return self.__decode_and_sign_tx_info(eth_private_key, self.signer.SignTransfer(to_account_index, asset_id, route_from, route_to, usdc_amount, fee, ctypes.c_char_p(memo.encode("utf-8")), skip_nonce, nonce, api_key_index, self.account_index))

    def sign_transfer_same_master_account(self, to_account_index: int, asset_id: int, route_from: int, route_to: int, usdc_amount: int, fee: int, memo: str, skip_nonce: int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        return self.__decode_tx_info(self.signer.SignTransfer(to_account_index, asset_id, route_from, route_to, usdc_amount, fee, ctypes.c_char_p(memo.encode("utf-8")), skip_nonce, nonce, api_key_index, self.account_index))

    def sign_create_public_pool(self, operator_fee: int, initial_total_shares: int, min_operator_share_rate: int, skip_nonce: int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        return self.__decode_tx_info(self.signer.SignCreatePublicPool(operator_fee, initial_total_shares, min_operator_share_rate, skip_nonce, nonce, api_key_index, self.account_index))

    def sign_update_public_pool(self, public_pool_index: int, status: int, operator_fee: int, min_operator_share_rate: int, skip_nonce: int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        return self.__decode_tx_info(self.signer.SignUpdatePublicPool(public_pool_index, status, operator_fee, min_operator_share_rate, skip_nonce, nonce, api_key_index, self.account_index))

    def sign_mint_shares(self, public_pool_index: int, share_amount: int, skip_nonce: int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        return self.__decode_tx_info(self.signer.SignMintShares(public_pool_index, share_amount, skip_nonce, nonce, api_key_index, self.account_index))

    def sign_burn_shares(self, public_pool_index: int, share_amount: int, skip_nonce: int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        return self.__decode_tx_info(self.signer.SignBurnShares(public_pool_index, share_amount, skip_nonce, nonce, api_key_index, self.account_index))

    def sign_stake_assets(self, staking_pool_index: int, share_amount: int, skip_nonce: int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        return self.__decode_tx_info(self.signer.SignStakeAssets(staking_pool_index, share_amount, skip_nonce, nonce, api_key_index, self.account_index))

    def sign_unstake_assets(self, staking_pool_index: int, share_amount: int, skip_nonce: int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        return self.__decode_tx_info(self.signer.SignUnstakeAssets(staking_pool_index, share_amount, skip_nonce, nonce, api_key_index, self.account_index))

    def sign_update_leverage(self, market_index: int, fraction: int, margin_mode: int, skip_nonce: int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        return self.__decode_tx_info(self.signer.SignUpdateLeverage(market_index, fraction, margin_mode, skip_nonce, nonce, api_key_index, self.account_index))

    def sign_update_margin(self, market_index: int, usdc_amount: int, direction: int, skip_nonce: int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        return self.__decode_tx_info(self.signer.SignUpdateMargin(market_index, usdc_amount, direction, skip_nonce, nonce, api_key_index, self.account_index))

    def sign_update_account_config(self, account_trading_mode: int, skip_nonce: int = SKIP_NONCE_OFF,
                                   nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX):
        return self.__decode_tx_info(self.signer.SignUpdateAccountConfig(account_trading_mode, skip_nonce, nonce, api_key_index,
                                                self.account_index))

    def sign_update_account_asset_config(self, asset_index: int, asset_margin_mode: int, skip_nonce: int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        return self.__decode_tx_info(self.signer.SignUpdateAccountAssetConfig(asset_index, asset_margin_mode, skip_nonce, nonce, api_key_index, self.account_index))

    def sign_binary_options_operator_create_market(self, market_slot: int, start_timestamp_ms: int, end_timestamp_ms: int, settlement_cap: int, settlement_type: int, default_price: int, taker_fee: int, maker_fee: int, min_base_amount: int, min_quote_amount: int, order_quote_limit: int, open_interest_limit: int, is_frozen: int, symbol: str, size_decimals: int, price_decimals: int, skip_nonce: int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        req = BinaryOptionsOperatorCreateMarketTxReq(
            MarketSlot=market_slot,
            StartTimestampMs=start_timestamp_ms,
            EndTimestampMs=end_timestamp_ms,
            SettlementCap=settlement_cap,
            SettlementType=settlement_type,
            DefaultPrice=default_price,
            TakerFee=taker_fee,
            MakerFee=maker_fee,
            MinBaseAmount=min_base_amount,
            MinQuoteAmount=min_quote_amount,
            OrderQuoteLimit=order_quote_limit,
            OpenInterestLimit=open_interest_limit,
            IsFrozen=is_frozen,
            Symbol=symbol.encode("utf-8"),
            SizeDecimals=size_decimals,
            PriceDecimals=price_decimals,
        )
        return self.__decode_tx_info(self.signer.SignBinaryOptionsOperatorCreateMarket(ctypes.byref(req), skip_nonce, nonce, api_key_index, self.account_index))

    def sign_binary_options_operator_update_market(self, market_slot: int, market_index: int, start_timestamp_ms: int, end_timestamp_ms: int, taker_fee: int, maker_fee: int, min_base_amount: int, min_quote_amount: int, order_quote_limit: int, open_interest_limit: int, is_frozen: int, skip_nonce: int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        req = BinaryOptionsOperatorUpdateMarketTxReq(
            MarketSlot=market_slot,
            MarketIndex=market_index,
            StartTimestampMs=start_timestamp_ms,
            EndTimestampMs=end_timestamp_ms,
            TakerFee=taker_fee,
            MakerFee=maker_fee,
            MinBaseAmount=min_base_amount,
            MinQuoteAmount=min_quote_amount,
            OrderQuoteLimit=order_quote_limit,
            OpenInterestLimit=open_interest_limit,
            IsFrozen=is_frozen,
        )
        return self.__decode_tx_info(self.signer.SignBinaryOptionsOperatorUpdateMarket(ctypes.byref(req), skip_nonce, nonce, api_key_index, self.account_index))

    def sign_binary_options_operator_settle_market(self, market_slot: int, market_index: int, settlement_price: int, is_refund: int, skip_nonce: int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        req = BinaryOptionsOperatorSettleMarketTxReq(
            MarketSlot=market_slot,
            MarketIndex=market_index,
            SettlementPrice=settlement_price,
            IsRefund=is_refund,
        )
        return self.__decode_tx_info(self.signer.SignBinaryOptionsOperatorSettleMarket(ctypes.byref(req), skip_nonce, nonce, api_key_index, self.account_index))

    def sign_set_mmp(
            self,
            system_asset_index: int,
            window_ms: int,
            frozen_time_ms: int,
            qty_limit: int,
            net_delta_limit: int,
            abs_delta_limit: int,
            net_vega_limit: int,
            abs_vega_limit: int,
            skip_nonce: int = SKIP_NONCE_OFF,
            nonce: int = DEFAULT_NONCE,
            api_key_index: int = DEFAULT_API_KEY_INDEX,
    ) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        req = SetMMPTxReq(
            SystemAssetIndex=system_asset_index,
            WindowMs=window_ms,
            FrozenTimeMs=frozen_time_ms,
            QtyLimit=qty_limit,
            NetDeltaLimit=net_delta_limit,
            AbsDeltaLimit=abs_delta_limit,
            NetVegaLimit=net_vega_limit,
            AbsVegaLimit=abs_vega_limit,
        )
        return self.__decode_tx_info(self.signer.SignSetMMP(ctypes.byref(req), skip_nonce, nonce, api_key_index, self.account_index))

    def sign_reset_mmp(
            self,
            system_asset_index: int,
            skip_nonce: int = SKIP_NONCE_OFF,
            nonce: int = DEFAULT_NONCE,
            api_key_index: int = DEFAULT_API_KEY_INDEX,
    ) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        return self.__decode_tx_info(self.signer.SignResetMMP(system_asset_index, skip_nonce, nonce, api_key_index, self.account_index))

    def sign_set_rfq(
            self,
            system_asset_index: int = NIL_SYSTEM_ASSET_INDEX,
            option_legs: Optional[Sequence[Union[RFQLegReq, Dict[str, Any]]]] = None,
            perp_leg: Optional[Union[RFQLegReq, Dict[str, Any]]] = None,
            spot_leg: Optional[Union[RFQLegReq, Dict[str, Any]]] = None,
            recipient_account_index: Optional[int] = None,
            rfq_expired_at: int = 0,
            eth_private_key: Optional[str] = None,
            skip_nonce: int = SKIP_NONCE_OFF,
            nonce: int = DEFAULT_NONCE,
            api_key_index: int = DEFAULT_API_KEY_INDEX,
    ) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        opt_legs = list(option_legs) if option_legs else []
        if len(opt_legs) > self.RFQ_MAX_OPTIONS_LEGS:
            return None, None, None, f"too many option legs: {len(opt_legs)} (max {self.RFQ_MAX_OPTIONS_LEGS})"
        is_directed = recipient_account_index is not None and recipient_account_index != self.NIL_ACCOUNT_INDEX
        if is_directed and not eth_private_key:
            return None, None, None, "eth_private_key is required for directed RFQs"
        option_array = (RFQLegReq * self.RFQ_MAX_OPTIONS_LEGS)()
        try:
            for i, leg in enumerate(opt_legs):
                option_array[i] = _to_rfq_leg(leg)

            req = SetRFQTxReq(
                SystemAssetIndex=system_asset_index,
                HasPerpLeg=1 if perp_leg is not None else 0,
                PerpLeg=_to_rfq_leg(perp_leg) if perp_leg is not None else RFQLegReq(),
                HasSpotLeg=1 if spot_leg is not None else 0,
                SpotLeg=_to_rfq_leg(spot_leg) if spot_leg is not None else RFQLegReq(),
                OptionLegCount=len(opt_legs),
                OptionLegs=option_array,
                HasRecipient=1 if is_directed else 0,
                RecipientAccountIndex=recipient_account_index if is_directed else 0,
                RFQExpiredAt=rfq_expired_at,
            )
        except (KeyError, TypeError, ValueError) as e:
            return None, None, None, str(e)
        res = self.signer.SignSetRFQ(ctypes.byref(req), skip_nonce, nonce, api_key_index, self.account_index)
        if is_directed:
            try:
                return self.__decode_and_sign_tx_info(eth_private_key, res)
            except (ValueError, TypeError) as e:
                return None, None, None, str(e)
        return self.__decode_tx_info(res)

    def sign_set_rfq_quote(
            self,
            rfq_index: int,
            bid_amount: Optional[int] = None,
            bid_expired_at: int = 0,
            ask_amount: Optional[int] = None,
            ask_expired_at: int = 0,
            skip_nonce: int = SKIP_NONCE_OFF,
            nonce: int = DEFAULT_NONCE,
            api_key_index: int = DEFAULT_API_KEY_INDEX,
    ) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        req = SetRFQQuoteTxReq(
            RFQIndex=rfq_index,
            HasBid=1 if bid_amount is not None else 0,
            BidAmount=bid_amount if bid_amount is not None else 0,
            BidExpiredAt=bid_expired_at if bid_amount is not None else 0,
            HasAsk=1 if ask_amount is not None else 0,
            AskAmount=ask_amount if ask_amount is not None else 0,
            AskExpiredAt=ask_expired_at if ask_amount is not None else 0,
        )
        return self.__decode_tx_info(self.signer.SignSetRFQQuote(ctypes.byref(req), skip_nonce, nonce, api_key_index, self.account_index))

    def sign_execute_rfq(
            self,
            rfq_index: int,
            is_ask: bool,
            limit_amount: Optional[int] = None,
            skip_nonce: int = SKIP_NONCE_OFF,
            nonce: int = DEFAULT_NONCE,
            api_key_index: int = DEFAULT_API_KEY_INDEX,
    ) -> Union[Tuple[str, str, str, None], Tuple[None, None, None, str]]:
        req = ExecuteRFQTxReq(
            RFQIndex=rfq_index,
            IsAsk=1 if is_ask else 0,
            HasLimit=1 if limit_amount is not None else 0,
            LimitAmount=limit_amount if limit_amount is not None else 0,
        )
        return self.__decode_tx_info(self.signer.SignExecuteRFQ(ctypes.byref(req), skip_nonce, nonce, api_key_index, self.account_index))

    @process_api_key_and_nonce
    async def create_order(
            self,
            market_index,
            client_order_index,
            base_amount,
            price,
            is_ask,
            order_type,
            time_in_force,
            reduce_only=False,
            trigger_price=NIL_TRIGGER_PRICE,
            order_expiry=DEFAULT_28_DAY_ORDER_EXPIRY,
            *,
            integrator_account_index: int = 0,
            integrator_taker_fee: int = 0,
            integrator_maker_fee: int = 0,
            self_trade_behavior_mode: int = 0,
            self_trade_equality_mode: int = 0,
            is_mmp: bool = False,
            skip_nonce : int = SKIP_NONCE_OFF,
            nonce: int = DEFAULT_NONCE,
            api_key_index: int = DEFAULT_API_KEY_INDEX
    ) -> Union[Tuple[CreateOrder, RespSendTx, None], Tuple[None, None, str]]:
        tx_type, tx_info, tx_hash, error = self.sign_create_order(
            market_index,
            client_order_index,
            base_amount,
            price,
            int(is_ask),
            order_type,
            time_in_force,
            reduce_only,
            trigger_price,
            order_expiry,
            integrator_account_index=integrator_account_index,
            integrator_taker_fee=integrator_taker_fee,
            integrator_maker_fee=integrator_maker_fee,
            self_trade_behavior_mode=self_trade_behavior_mode,
            self_trade_equality_mode=self_trade_equality_mode,
            is_mmp=is_mmp,
            skip_nonce=skip_nonce,
            nonce=nonce,
            api_key_index=api_key_index,
        )
        if error is not None:
            return None, None, error

        logging.debug(f"Create Order TxHash: {tx_hash} TxInfo: {tx_info}")
        api_response = await self.send_tx(tx_type=tx_type, tx_info=tx_info)
        logging.debug(f"Create Order Send. TxResponse: {api_response}")
        return CreateOrder.from_json(tx_info), api_response, None

    @process_api_key_and_nonce
    async def create_grouped_orders(
            self,
            grouping_type: int,
            orders: List[CreateOrderTxReq],
            *,
            integrator_account_index: int = 0,
            integrator_taker_fee: int = 0,
            integrator_maker_fee: int = 0,
            self_trade_behavior_mode: int = 0,
            self_trade_equality_mode: int = 0,
            skip_nonce : int = SKIP_NONCE_OFF,
            nonce: int = DEFAULT_NONCE,
            api_key_index: int = DEFAULT_API_KEY_INDEX
    ) ->Union[Tuple[CreateGroupedOrders, RespSendTx, None], Tuple[None, None, str]]:
        tx_type, tx_info, tx_hash, error = self.sign_create_grouped_orders(
            grouping_type,
            orders,
            integrator_account_index=integrator_account_index,
            integrator_taker_fee=integrator_taker_fee,
            integrator_maker_fee=integrator_maker_fee,
            self_trade_behavior_mode=self_trade_behavior_mode,
            self_trade_equality_mode=self_trade_equality_mode,
            skip_nonce=skip_nonce,
            nonce=nonce,
            api_key_index=api_key_index
        )
        if error is not None:
            return None, None, error

        logging.debug(f"Create Grouped Orders TxHash: {tx_hash} TxInfo: {tx_info}")
        api_response = await self.send_tx(tx_type=tx_type, tx_info=tx_info)
        logging.debug(f"Create Grouped Orders Send. TxResponse: {api_response}")
        return CreateGroupedOrders.from_json(tx_info), api_response, None

    async def create_market_order(
            self,
            market_index,
            client_order_index,
            base_amount,
            avg_execution_price,
            is_ask,
            reduce_only: bool = False,
            *,
            integrator_account_index: int = 0,
            integrator_taker_fee: int = 0,
            integrator_maker_fee: int = 0,
            self_trade_behavior_mode: int = 0,
            self_trade_equality_mode: int = 0,
            skip_nonce: int = SKIP_NONCE_OFF,
            nonce: int = DEFAULT_NONCE,
            api_key_index: int = DEFAULT_API_KEY_INDEX
    ) -> Union[Tuple[CreateOrder, RespSendTx, None], Tuple[None, None, str]]:
        return await self.create_order(
            market_index,
            client_order_index,
            base_amount,
            price=avg_execution_price,
            is_ask=is_ask,
            order_type=self.ORDER_TYPE_MARKET,
            time_in_force=self.ORDER_TIME_IN_FORCE_IMMEDIATE_OR_CANCEL,
            order_expiry=self.DEFAULT_IOC_EXPIRY,
            reduce_only=reduce_only,
            integrator_account_index=integrator_account_index,
            integrator_taker_fee=integrator_taker_fee,
            integrator_maker_fee=integrator_maker_fee,
            self_trade_behavior_mode=self_trade_behavior_mode,
            self_trade_equality_mode=self_trade_equality_mode,
            skip_nonce=skip_nonce,
            nonce=nonce,
            api_key_index=api_key_index,
        )

    # returns best price as integer
    async def get_best_price(self, market_index, is_ask, ob_orders=None) -> int:
        if ob_orders is None:
            ob_orders = await self.order_api.order_book_orders(market_index, 1)
        ideal_price = int((ob_orders.bids[0].price if is_ask else ob_orders.asks[0].price).replace(".", ""))
        return ideal_price

    async def get_potential_execution_price(self, market_index, amount, is_ask, is_amount_base=True, ob_orders=None) -> (float, int):
        if ob_orders is None:
            ob_orders = await self.order_api.order_book_orders(market_index, 100)
        matched_usd_amount, matched_size = 0, 0
        for ob_order in (ob_orders.bids if is_ask else ob_orders.asks):
            if (is_amount_base and matched_size == amount) or (not is_amount_base and matched_usd_amount == amount):
                break
            curr_order_price = int(ob_order.price.replace(".", ""))
            curr_order_size = int(ob_order.remaining_base_amount.replace(".", ""))
            max_possible_order_size = amount - matched_size if is_amount_base else Fraction(amount - matched_usd_amount, curr_order_price)

            to_be_used_order_size = min(max_possible_order_size, curr_order_size)
            matched_usd_amount += curr_order_price * to_be_used_order_size
            matched_size += to_be_used_order_size

        potential_execution_price = matched_usd_amount / matched_size

        return potential_execution_price, (matched_size if is_amount_base else matched_usd_amount)

    async def create_market_order_quote_amount(
            self,
            market_index,
            client_order_index,
            quote_amount,
            max_slippage,
            is_ask,
            reduce_only: bool = False,
            *,
            integrator_account_index: int = 0,
            integrator_taker_fee: int = 0,
            integrator_maker_fee: int = 0,
            ideal_price=None,
            skip_nonce: int = SKIP_NONCE_OFF,
            nonce: int = DEFAULT_NONCE,
            api_key_index: int = DEFAULT_API_KEY_INDEX,
    ):
        quote_amount = int(quote_amount * 1e6)
        ob_orders = await self.order_api.order_book_orders(market_index, 100)
        if ideal_price is None:
            logging.debug(
                "Doing an API call to get the current ideal price. You can also provide it yourself to avoid this.")
            ideal_price = await self.get_best_price(market_index, is_ask, ob_orders=ob_orders)
        acceptable_execution_price = round(ideal_price * (1 + max_slippage * (-1 if is_ask else 1)))

        potential_execution_price, matched_usd_amount = await self.get_potential_execution_price(
            market_index,
            quote_amount,
            is_ask,
            is_amount_base=False,
            ob_orders=ob_orders
        )

        if (is_ask and potential_execution_price < acceptable_execution_price) or (not is_ask and potential_execution_price > acceptable_execution_price):
            return None, None, "Excessive slippage"
        if matched_usd_amount < quote_amount:
            return None, None, "Cannot be sure slippage will be acceptable due to the high size"

        # one can choose between int or round depending on purpose, doesn't really much
        base_amount = int(quote_amount / potential_execution_price)
        if base_amount <= 0:
            return None, None, "Order size is too small"
        return await self.create_order(
            market_index,
            client_order_index,
            base_amount,
            price=round(acceptable_execution_price), # just in case, limits size for slippage
            is_ask=is_ask,
            order_type=self.ORDER_TYPE_MARKET,
            time_in_force=self.ORDER_TIME_IN_FORCE_IMMEDIATE_OR_CANCEL,
            order_expiry=self.DEFAULT_IOC_EXPIRY,
            reduce_only=reduce_only,
            integrator_account_index=integrator_account_index,
            integrator_taker_fee=integrator_taker_fee,
            integrator_maker_fee=integrator_maker_fee,
            skip_nonce=skip_nonce,
            nonce=nonce,
            api_key_index=api_key_index,
        )

    # will only do the amount such that the slippage is limited to the value provided
    async def create_market_order_limited_slippage(
            self,
            market_index,
            client_order_index,
            base_amount,
            max_slippage,
            is_ask,
            reduce_only: bool = False,
            *,
            integrator_account_index: int = 0,
            integrator_taker_fee: int = 0,
            integrator_maker_fee: int = 0,
            ideal_price=None,
            skip_nonce: int = SKIP_NONCE_OFF,
            nonce: int = DEFAULT_NONCE,
            api_key_index: int = DEFAULT_API_KEY_INDEX,
    ) -> Union[Tuple[CreateOrder, RespSendTx, None], Tuple[None, None, str]]:
        if ideal_price is None:
            logging.debug(
                "Create market order limited slippage is doing an API call to get the current ideal price. You can also provide it yourself to avoid this.")
            ideal_price = await self.get_best_price(market_index, is_ask)

        acceptable_execution_price = round(ideal_price * (1 + max_slippage * (-1 if is_ask else 1)))
        return await self.create_order(
            market_index,
            client_order_index,
            base_amount,
            price=acceptable_execution_price,
            is_ask=is_ask,
            order_type=self.ORDER_TYPE_MARKET,
            time_in_force=self.ORDER_TIME_IN_FORCE_IMMEDIATE_OR_CANCEL,
            order_expiry=self.DEFAULT_IOC_EXPIRY,
            reduce_only=reduce_only,
            integrator_account_index=integrator_account_index,
            integrator_taker_fee=integrator_taker_fee,
            integrator_maker_fee=integrator_maker_fee,
            skip_nonce=skip_nonce,
            nonce=nonce,
            api_key_index=api_key_index,
        )

    # will only execute the order if it executes with slippage <= max_slippage
    async def create_market_order_if_slippage(
            self,
            market_index,
            client_order_index,
            base_amount,
            max_slippage,
            is_ask,
            reduce_only: bool = False,
            *,
            integrator_account_index: int = 0,
            integrator_taker_fee: int = 0,
            integrator_maker_fee: int = 0,
            ideal_price=None,
            skip_nonce: int = SKIP_NONCE_OFF,
            nonce: int = DEFAULT_NONCE,
            api_key_index: int = DEFAULT_API_KEY_INDEX,
    ) -> Union[Tuple[CreateOrder, RespSendTx, None], Tuple[None, None, str]]:
        ob_orders = await self.order_api.order_book_orders(market_index, 100)
        if ideal_price is None:
            ideal_price = await self.get_best_price(market_index, is_ask, ob_orders)
        potential_execution_price, matched_size = await self.get_potential_execution_price(
            market_index,
            base_amount,
            is_ask,
            is_amount_base=True,
            ob_orders=ob_orders
        )

        acceptable_execution_price = ideal_price * (1 + max_slippage * (-1 if is_ask else 1))
        if (is_ask and potential_execution_price < acceptable_execution_price) or (not is_ask and potential_execution_price > acceptable_execution_price):
            return None, None, "Excessive slippage"

        if matched_size < base_amount:
            return None, None, "Cannot be sure slippage will be acceptable due to the high size"

        return await self.create_order(
            market_index,
            client_order_index,
            base_amount,
            price=round(acceptable_execution_price),
            is_ask=is_ask,
            order_type=self.ORDER_TYPE_MARKET,
            time_in_force=self.ORDER_TIME_IN_FORCE_IMMEDIATE_OR_CANCEL,
            order_expiry=self.DEFAULT_IOC_EXPIRY,
            reduce_only=reduce_only,
            integrator_account_index=integrator_account_index,
            integrator_taker_fee=integrator_taker_fee,
            integrator_maker_fee=integrator_maker_fee,
            skip_nonce=skip_nonce,
            nonce=nonce,
            api_key_index=api_key_index,
        )

    @process_api_key_and_nonce
    async def cancel_order(self, market_index, order_index, skip_nonce : int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX
                           ) -> Union[Tuple[CancelOrder, RespSendTx, None], Tuple[None, None, str]]:
        tx_type, tx_info, tx_hash, error = self.sign_cancel_order(market_index, order_index, skip_nonce, nonce, api_key_index)

        if error is not None:
            return None, None, error

        logging.debug(f"Cancel Order TxHash: {tx_hash} TxInfo: {tx_info}")
        api_response = await self.send_tx(tx_type=tx_type, tx_info=tx_info)
        logging.debug(f"Cancel Order Send. TxResponse: {api_response}")
        return CancelOrder.from_json(tx_info), api_response, None

    async def create_tp_order(
            self,
            market_index,
            client_order_index,
            base_amount,
            trigger_price,
            price,
            is_ask,
            reduce_only=False,
            *,
            integrator_account_index: int = 0,
            integrator_taker_fee: int = 0,
            integrator_maker_fee: int = 0,
            skip_nonce: int = SKIP_NONCE_OFF,
            nonce: int = DEFAULT_NONCE,
            api_key_index: int = DEFAULT_API_KEY_INDEX
      ) -> Union[Tuple[CreateOrder, RespSendTx, None], Tuple[None, None, str]]:
        return await self.create_order(
            market_index,
            client_order_index,
            base_amount,
            price,
            is_ask,
            self.ORDER_TYPE_TAKE_PROFIT,
            self.ORDER_TIME_IN_FORCE_IMMEDIATE_OR_CANCEL,
            reduce_only,
            trigger_price,
            self.DEFAULT_28_DAY_ORDER_EXPIRY,
            integrator_account_index=integrator_account_index,
            integrator_taker_fee=integrator_taker_fee,
            integrator_maker_fee=integrator_maker_fee,
            skip_nonce=skip_nonce,
            nonce=nonce,
            api_key_index=api_key_index,
        )

    async def create_tp_limit_order(
            self,
            market_index,
            client_order_index,
            base_amount,
            trigger_price,
            price,
            is_ask,
            reduce_only=False,
            *,
            integrator_account_index: int = 0,
            integrator_taker_fee: int = 0,
            integrator_maker_fee: int = 0,
            skip_nonce: int = SKIP_NONCE_OFF,
            nonce: int = DEFAULT_NONCE,
            api_key_index: int = DEFAULT_API_KEY_INDEX
        ) -> Union[Tuple[CreateOrder, RespSendTx, None], Tuple[None, None, str]]:
        return await self.create_order(
            market_index,
            client_order_index,
            base_amount,
            price,
            is_ask,
            self.ORDER_TYPE_TAKE_PROFIT_LIMIT,
            self.ORDER_TIME_IN_FORCE_GOOD_TILL_TIME,
            reduce_only,
            trigger_price,
            self.DEFAULT_28_DAY_ORDER_EXPIRY,
            integrator_account_index=integrator_account_index,
            integrator_taker_fee=integrator_taker_fee,
            integrator_maker_fee=integrator_maker_fee,
            skip_nonce=skip_nonce,
            nonce=nonce,
            api_key_index=api_key_index,
        )

    async def create_sl_order(
            self,
            market_index,
            client_order_index,
            base_amount,
            trigger_price,
            price,
            is_ask,
            reduce_only=False,
            *,
            integrator_account_index: int = 0,
            integrator_taker_fee: int = 0,
            integrator_maker_fee: int = 0,
            skip_nonce: int = SKIP_NONCE_OFF,
            nonce: int = DEFAULT_NONCE,
            api_key_index: int = DEFAULT_API_KEY_INDEX
        ) -> Union[Tuple[CreateOrder, RespSendTx, None], Tuple[None, None, str]]:
        return await self.create_order(
            market_index,
            client_order_index,
            base_amount,
            price,
            is_ask,
            self.ORDER_TYPE_STOP_LOSS,
            self.ORDER_TIME_IN_FORCE_IMMEDIATE_OR_CANCEL,
            reduce_only,
            trigger_price,
            self.DEFAULT_28_DAY_ORDER_EXPIRY,
            integrator_account_index=integrator_account_index,
            integrator_taker_fee=integrator_taker_fee,
            integrator_maker_fee=integrator_maker_fee,
            skip_nonce=skip_nonce,
            nonce=nonce,
            api_key_index=api_key_index,
        )

    async def create_sl_limit_order(
            self,
            market_index,
            client_order_index,
            base_amount,
            trigger_price,
            price,
            is_ask,
            reduce_only=False,
            *,
            integrator_account_index: int = 0,
            integrator_taker_fee: int = 0,
            integrator_maker_fee: int = 0,
            skip_nonce: int = SKIP_NONCE_OFF,
            nonce: int = DEFAULT_NONCE,
            api_key_index: int = DEFAULT_API_KEY_INDEX
        ) -> Union[Tuple[CreateOrder, RespSendTx, None], Tuple[None, None, str]]:
        return await self.create_order(
            market_index,
            client_order_index,
            base_amount,
            price,
            is_ask,
            self.ORDER_TYPE_STOP_LOSS_LIMIT,
            self.ORDER_TIME_IN_FORCE_GOOD_TILL_TIME,
            reduce_only,
            trigger_price,
            self.DEFAULT_28_DAY_ORDER_EXPIRY,
            integrator_account_index=integrator_account_index,
            integrator_taker_fee=integrator_taker_fee,
            integrator_maker_fee=integrator_maker_fee,
            skip_nonce=skip_nonce,
            nonce=nonce,
            api_key_index=api_key_index,
        )

    @process_api_key_and_nonce
    async def withdraw(self, asset_id: int, route_type: int, amount: float, skip_nonce : int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX) -> Union[Tuple[Withdraw, RespSendTx, None], Tuple[None, None, str]]:
        if asset_id in self.ASSET_TO_TICKER_SCALE:
            amount = int(amount * self.ASSET_TO_TICKER_SCALE[asset_id])
        else:
            raise ValueError(f"Unsupported asset id: {asset_id}")

        tx_type, tx_info, tx_hash, error = self.sign_withdraw(asset_id, route_type, amount, skip_nonce, nonce, api_key_index)
        if error is not None:
            return None, None, error

        logging.debug(f"Withdraw TxHash: {tx_hash} TxInfo: {tx_info}")
        api_response = await self.send_tx(tx_type=tx_type, tx_info=tx_info)
        logging.debug(f"Withdraw Send. TxResponse: {api_response}")
        return Withdraw.from_json(tx_info), api_response, None

    @process_api_key_and_nonce
    async def create_sub_account(self, skip_nonce : int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX):
        tx_type, tx_info, tx_hash, error = self.sign_create_sub_account(skip_nonce, nonce, api_key_index)
        if error is not None:
            return None, None, error

        logging.debug(f"Create Sub Account TxHash: {tx_hash} TxInfo: {tx_info}")
        api_response = await self.send_tx(tx_type=tx_type, tx_info=tx_info)
        logging.debug(f"Create Sub Account Send. TxResponse: {api_response}")
        return tx_info, api_response, None

    @process_api_key_and_nonce
    async def cancel_all_orders(self, time_in_force, timestamp_ms, cancel_all_market_index: int = NIL_MARKET_INDEX, skip_nonce : int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX)-> Union[Tuple[Withdraw, RespSendTx, None], Tuple[None, None, str]]:
        tx_type, tx_info, tx_hash, error = self.sign_cancel_all_orders(time_in_force, timestamp_ms, cancel_all_market_index, skip_nonce, nonce, api_key_index)
        if error is not None:
            return None, None, error

        logging.debug(f"Cancel All Orders TxHash: {tx_hash} TxInfo: {tx_info}")
        api_response = await self.send_tx(tx_type=tx_type, tx_info=tx_info)
        logging.debug(f"Cancel All Orders Send. TxResponse: {api_response}")
        return tx_info, api_response, None

    @process_api_key_and_nonce
    async def modify_order(
            self,
            market_index,
            order_index,
            base_amount,
            price,
            trigger_price=NIL_TRIGGER_PRICE,
            *,
            integrator_account_index: int = 0,
            integrator_taker_fee: int = 0,
            integrator_maker_fee: int = 0,
            self_trade_behavior_mode: int = 0,
            self_trade_equality_mode: int = 0,
            order_version: int = NIL_ORDER_VERSION,
            skip_nonce: int = SKIP_NONCE_OFF,
            nonce: int = DEFAULT_NONCE,
            api_key_index: int = DEFAULT_API_KEY_INDEX
    ):
        tx_type, tx_info, tx_hash, error = self.sign_modify_order(
            market_index,
            order_index,
            base_amount,
            price,
            trigger_price,
            integrator_account_index=integrator_account_index,
            integrator_taker_fee=integrator_taker_fee,
            integrator_maker_fee=integrator_maker_fee,
            self_trade_behavior_mode=self_trade_behavior_mode,
            self_trade_equality_mode=self_trade_equality_mode,
            order_version=order_version,
            skip_nonce=skip_nonce,
            nonce=nonce,
            api_key_index=api_key_index
        )
        if error is not None:
            return None, None, error

        logging.debug(f"Modify Order TxHash: {tx_hash} TxInfo: {tx_info}")
        api_response = await self.send_tx(tx_type=tx_type, tx_info=tx_info)
        logging.debug(f"Modify Order Send. TxResponse: {api_response}")
        return tx_info, api_response, None

    @process_api_key_and_nonce
    async def approve_integrator(
            self,
            integrator_account_index: int,
            max_perps_taker_fee: int,
            max_perps_maker_fee: int,
            max_spot_taker_fee: int,
            max_spot_maker_fee: int,
            approval_expiry: int,
            skip_nonce: int = SKIP_NONCE_OFF,
            nonce: int = DEFAULT_NONCE,
            api_key_index: int = DEFAULT_API_KEY_INDEX,
            eth_private_key: Optional[str] = None,
    ):
        tx_type, tx_info, tx_hash, error = self.sign_approve_integrator(
            eth_private_key,
            integrator_account_index,
            max_perps_taker_fee,
            max_perps_maker_fee,
            max_spot_taker_fee,
            max_spot_maker_fee,
            approval_expiry,
            skip_nonce,
            nonce,
            api_key_index
        )
        if error is not None:
            return None, None, error

        logging.debug(f"Approve Integrator TxHash: {tx_hash} TxInfo: {tx_info}")
        api_response = await self.send_tx(tx_type=tx_type, tx_info=tx_info)
        logging.debug(f"Approve Integrator Send. TxResponse: {api_response}")
        return tx_info, api_response, None

    @process_api_key_and_nonce
    async def transfer(self, eth_private_key: str, to_account_index: int, asset_id: int, route_from: int, route_to: int, amount: float, fee: int, memo: str, skip_nonce : int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX):
        if asset_id in self.ASSET_TO_TICKER_SCALE:
            amount = int(amount * self.ASSET_TO_TICKER_SCALE[asset_id])
        else:
            raise ValueError(f"Unsupported asset id: {asset_id}")

        tx_type, tx_info, tx_hash, error = self.sign_transfer(eth_private_key, to_account_index, asset_id, route_from, route_to, amount, fee, memo, skip_nonce, nonce, api_key_index)
        if error is not None:
            return None, None, error

        logging.debug(f"Transfer TxHash: {tx_hash} TxInfo: {tx_info}")
        api_response = await self.send_tx(tx_type=tx_type, tx_info=tx_info)
        logging.debug(f"Transfer Send. TxResponse: {api_response}")
        return tx_info, api_response, None

    @process_api_key_and_nonce
    async def transfer_same_master_account(self, to_account_index: int, asset_id: int, route_from: int, route_to: int, amount: float, fee: int, memo: str, skip_nonce : int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX):
        if asset_id in self.ASSET_TO_TICKER_SCALE:
            amount = int(amount * self.ASSET_TO_TICKER_SCALE[asset_id])
        else:
            raise ValueError(f"Unsupported asset id: {asset_id}")

        tx_type, tx_info, tx_hash, error = self.sign_transfer_same_master_account(to_account_index, asset_id, route_from, route_to, amount, fee, memo, skip_nonce, nonce, api_key_index)
        if error is not None:
            return None, None, error

        logging.debug(f"Transfer TxHash: {tx_hash} TxInfo: {tx_info}")
        api_response = await self.send_tx(tx_type=tx_type, tx_info=tx_info)
        logging.debug(f"Transfer Send. TxResponse: {api_response}")
        return tx_info, api_response, None

    @process_api_key_and_nonce
    async def create_public_pool(
            self, operator_fee, initial_total_shares, min_operator_share_rate, skip_nonce : int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX
    ):
        tx_type, tx_info, tx_hash, error = self.sign_create_public_pool(
            operator_fee, initial_total_shares, min_operator_share_rate, skip_nonce, nonce, api_key_index
        )
        if error is not None:
            return None, None, error

        logging.debug(f"Create Public Pool TxHash: {tx_hash} TxInfo: {tx_info}")
        api_response = await self.send_tx(tx_type=tx_type, tx_info=tx_info)
        logging.debug(f"Create Public Pool Send. TxResponse: {api_response}")
        return tx_info, api_response, None

    @process_api_key_and_nonce
    async def update_public_pool(
            self, public_pool_index, status, operator_fee, min_operator_share_rate, skip_nonce : int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX
    ):
        tx_type, tx_info, tx_hash, error = self.sign_update_public_pool(
            public_pool_index, status, operator_fee, min_operator_share_rate, skip_nonce, nonce, api_key_index
        )
        if error is not None:
            return None, None, error

        logging.debug(f"Update Public Pool TxHash: {tx_hash} TxInfo: {tx_info}")
        api_response = await self.send_tx(tx_type=tx_type, tx_info=tx_info)
        logging.debug(f"Update Public Pool Send. TxResponse: {api_response}")
        return tx_info, api_response, None

    @process_api_key_and_nonce
    async def mint_shares(self, public_pool_index, share_amount, skip_nonce : int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX):
        tx_type, tx_info, tx_hash, error = self.sign_mint_shares(public_pool_index, share_amount, skip_nonce, nonce, api_key_index)
        if error is not None:
            return None, None, error

        logging.debug(f"Mint Shares TxHash: {tx_hash} TxInfo: {tx_info}")
        api_response = await self.send_tx(tx_type=tx_type, tx_info=tx_info)
        logging.debug(f"Mint Shares Send. TxResponse: {api_response}")
        return tx_info, api_response, None

    @process_api_key_and_nonce
    async def burn_shares(self, public_pool_index, share_amount, skip_nonce : int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX):
        tx_type, tx_info, tx_hash, error = self.sign_burn_shares(public_pool_index, share_amount, skip_nonce, nonce, api_key_index)
        if error is not None:
            return None, None, error

        logging.debug(f"Burn Shares TxHash: {tx_hash} TxInfo: {tx_info}")
        api_response = await self.send_tx(tx_type=tx_type, tx_info=tx_info)
        logging.debug(f"Burn Shares Send. TxResponse: {api_response}")
        return tx_info, api_response, None

    @process_api_key_and_nonce
    async def stake_assets(self, staking_pool_index, share_amount, skip_nonce : int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX):
        tx_type, tx_info, tx_hash, error = self.sign_stake_assets(staking_pool_index, share_amount, skip_nonce, nonce, api_key_index)
        if error is not None:
            return None, None, error

        logging.debug(f"Stake Assets TxHash: {tx_hash} TxInfo: {tx_info}")
        api_response = await self.send_tx(tx_type=tx_type, tx_info=tx_info)
        logging.debug(f"Stake Assets Send. TxResponse: {api_response}")
        return tx_info, api_response, None

    @process_api_key_and_nonce
    async def unstake_assets(self, staking_pool_index, share_amount, skip_nonce : int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX):
        tx_type, tx_info, tx_hash, error = self.sign_unstake_assets(staking_pool_index, share_amount, skip_nonce, nonce, api_key_index)
        if error is not None:
            return None, None, error

        logging.debug(f"Unstake Assets TxHash: {tx_hash} TxInfo: {tx_info}")
        api_response = await self.send_tx(tx_type=tx_type, tx_info=tx_info)
        logging.debug(f"Unstake Assets Send. TxResponse: {api_response}")
        return tx_info, api_response, None

    @process_api_key_and_nonce
    async def update_leverage(self, market_index, margin_mode, leverage, skip_nonce : int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX):
        imf = int(10_000 / leverage)
        tx_type, tx_info, tx_hash, error = self.sign_update_leverage(market_index, imf, margin_mode, skip_nonce, nonce, api_key_index)

        if error is not None:
            return None, None, error

        logging.debug(f"Update Leverage TxHash: {tx_hash} TxInfo: {tx_info}")
        api_response = await self.send_tx(tx_type=tx_type, tx_info=tx_info)
        logging.debug(f"Update Leverage Tx Response: {api_response}")
        return tx_info, api_response, None

    @process_api_key_and_nonce
    async def update_margin(self, market_index: int, usdc_amount: float, direction: int, skip_nonce : int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX):
        usdc_amount = int(usdc_amount * self.USDC_TICKER_SCALE)
        tx_type, tx_info, tx_hash, error = self.sign_update_margin(market_index, usdc_amount, direction, skip_nonce, nonce, api_key_index)

        if error is not None:
            return None, None, error

        logging.debug(f"Update Margin TxHash: {tx_hash} TxInfo: {tx_info}")
        api_response = await self.send_tx(tx_type=tx_type, tx_info=tx_info)
        logging.debug(f"Update Margin Tx Response: {api_response}")
        return tx_info, api_response, None

    @process_api_key_and_nonce
    async def update_account_config(self, account_trading_mode: int, skip_nonce: int = SKIP_NONCE_OFF,
                                    nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX):
        tx_type, tx_info, tx_hash, error = self.sign_update_account_config(account_trading_mode, skip_nonce, nonce,
                                                                           api_key_index)
        if error is not None:
            return None, None, error
        api_response = await self.send_tx(tx_type=tx_type, tx_info=tx_info)
        return tx_info, api_response, None

    @process_api_key_and_nonce
    async def update_account_asset_config(self, asset_index: int, asset_margin_mode: int, skip_nonce: int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX):
        tx_type, tx_info, tx_hash, error = self.sign_update_account_asset_config(
            asset_index, asset_margin_mode, skip_nonce, nonce, api_key_index
        )
        if error is not None:
            return None, None, error
        api_response = await self.send_tx(tx_type=tx_type, tx_info=tx_info)
        return tx_info, api_response, None

    @process_api_key_and_nonce
    async def binary_options_operator_create_market(self, market_slot: int, start_timestamp_ms: int, end_timestamp_ms: int, settlement_cap: int, settlement_type: int, default_price: int, taker_fee: int, maker_fee: int, min_base_amount: int, min_quote_amount: int, order_quote_limit: int, open_interest_limit: int, is_frozen: int, symbol: str, size_decimals: int, price_decimals: int, skip_nonce: int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX):
        tx_type, tx_info, tx_hash, error = self.sign_binary_options_operator_create_market(
            market_slot, start_timestamp_ms, end_timestamp_ms, settlement_cap, settlement_type, default_price, taker_fee, maker_fee, min_base_amount, min_quote_amount, order_quote_limit, open_interest_limit, is_frozen, symbol, size_decimals, price_decimals, skip_nonce, nonce, api_key_index
        )
        if error is not None:
            return None, None, error
        api_response = await self.send_tx(tx_type=tx_type, tx_info=tx_info)
        return tx_info, api_response, None

    @process_api_key_and_nonce
    async def binary_options_operator_update_market(self, market_slot: int, market_index: int, start_timestamp_ms: int, end_timestamp_ms: int, taker_fee: int, maker_fee: int, min_base_amount: int, min_quote_amount: int, order_quote_limit: int, open_interest_limit: int, is_frozen: int, skip_nonce: int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX):
        tx_type, tx_info, tx_hash, error = self.sign_binary_options_operator_update_market(
            market_slot, market_index, start_timestamp_ms, end_timestamp_ms, taker_fee, maker_fee, min_base_amount, min_quote_amount, order_quote_limit, open_interest_limit, is_frozen, skip_nonce, nonce, api_key_index
        )
        if error is not None:
            return None, None, error
        api_response = await self.send_tx(tx_type=tx_type, tx_info=tx_info)
        return tx_info, api_response, None

    @process_api_key_and_nonce
    async def binary_options_operator_settle_market(self, market_slot: int, market_index: int, settlement_price: int, is_refund: int, skip_nonce: int = SKIP_NONCE_OFF, nonce: int = DEFAULT_NONCE, api_key_index: int = DEFAULT_API_KEY_INDEX):
        tx_type, tx_info, tx_hash, error = self.sign_binary_options_operator_settle_market(
            market_slot, market_index, settlement_price, is_refund, skip_nonce, nonce, api_key_index
        )
        if error is not None:
            return None, None, error
        api_response = await self.send_tx(tx_type=tx_type, tx_info=tx_info)
        return tx_info, api_response, None

    @process_api_key_and_nonce
    async def set_mmp(
            self,
            system_asset_index: int,
            window_ms: int,
            frozen_time_ms: int,
            qty_limit: int,
            net_delta_limit: int,
            abs_delta_limit: int,
            net_vega_limit: int,
            abs_vega_limit: int,
            skip_nonce: int = SKIP_NONCE_OFF,
            nonce: int = DEFAULT_NONCE,
            api_key_index: int = DEFAULT_API_KEY_INDEX,
    ):
        tx_type, tx_info, tx_hash, error = self.sign_set_mmp(
            system_asset_index,
            window_ms,
            frozen_time_ms,
            qty_limit,
            net_delta_limit,
            abs_delta_limit,
            net_vega_limit,
            abs_vega_limit,
            skip_nonce,
            nonce,
            api_key_index,
        )
        if error is not None:
            return None, None, error
        api_response = await self.send_tx(tx_type=tx_type, tx_info=tx_info)
        return tx_info, api_response, None

    @process_api_key_and_nonce
    async def reset_mmp(
            self,
            system_asset_index: int,
            skip_nonce: int = SKIP_NONCE_OFF,
            nonce: int = DEFAULT_NONCE,
            api_key_index: int = DEFAULT_API_KEY_INDEX,
    ):
        tx_type, tx_info, tx_hash, error = self.sign_reset_mmp(
            system_asset_index,
            skip_nonce,
            nonce,
            api_key_index,
        )
        if error is not None:
            return None, None, error
        api_response = await self.send_tx(tx_type=tx_type, tx_info=tx_info)
        return tx_info, api_response, None

    @process_api_key_and_nonce
    async def set_rfq(
            self,
            system_asset_index: int = NIL_SYSTEM_ASSET_INDEX,
            option_legs: Optional[Sequence[Union[RFQLegReq, Dict[str, Any]]]] = None,
            perp_leg: Optional[Union[RFQLegReq, Dict[str, Any]]] = None,
            spot_leg: Optional[Union[RFQLegReq, Dict[str, Any]]] = None,
            recipient_account_index: Optional[int] = None,
            rfq_expired_at: int = 0,
            eth_private_key: Optional[str] = None,
            skip_nonce: int = SKIP_NONCE_OFF,
            nonce: int = DEFAULT_NONCE,
            api_key_index: int = DEFAULT_API_KEY_INDEX,
    ):
        tx_type, tx_info, tx_hash, error = self.sign_set_rfq(
            system_asset_index=system_asset_index,
            option_legs=option_legs,
            perp_leg=perp_leg,
            spot_leg=spot_leg,
            recipient_account_index=recipient_account_index,
            rfq_expired_at=rfq_expired_at,
            eth_private_key=eth_private_key,
            skip_nonce=skip_nonce,
            nonce=nonce,
            api_key_index=api_key_index,
        )
        if error is not None:
            return None, None, error
        api_response = await self.send_tx(tx_type=tx_type, tx_info=tx_info)
        return tx_info, api_response, None

    @process_api_key_and_nonce
    async def set_rfq_quote(
            self,
            rfq_index: int,
            bid_amount: Optional[int] = None,
            bid_expired_at: int = 0,
            ask_amount: Optional[int] = None,
            ask_expired_at: int = 0,
            skip_nonce: int = SKIP_NONCE_OFF,
            nonce: int = DEFAULT_NONCE,
            api_key_index: int = DEFAULT_API_KEY_INDEX,
    ):
        tx_type, tx_info, tx_hash, error = self.sign_set_rfq_quote(
            rfq_index=rfq_index,
            bid_amount=bid_amount,
            bid_expired_at=bid_expired_at,
            ask_amount=ask_amount,
            ask_expired_at=ask_expired_at,
            skip_nonce=skip_nonce,
            nonce=nonce,
            api_key_index=api_key_index,
        )
        if error is not None:
            return None, None, error
        api_response = await self.send_tx(tx_type=tx_type, tx_info=tx_info)
        return tx_info, api_response, None

    @process_api_key_and_nonce
    async def execute_rfq(
            self,
            rfq_index: int,
            is_ask: bool,
            limit_amount: Optional[int] = None,
            skip_nonce: int = SKIP_NONCE_OFF,
            nonce: int = DEFAULT_NONCE,
            api_key_index: int = DEFAULT_API_KEY_INDEX,
    ):
        tx_type, tx_info, tx_hash, error = self.sign_execute_rfq(
            rfq_index=rfq_index,
            is_ask=is_ask,
            limit_amount=limit_amount,
            skip_nonce=skip_nonce,
            nonce=nonce,
            api_key_index=api_key_index,
        )
        if error is not None:
            return None, None, error
        api_response = await self.send_tx(tx_type=tx_type, tx_info=tx_info)
        return tx_info, api_response, None


    async def send_tx(self, tx_type: StrictInt, tx_info: str) -> RespSendTx:
        if tx_info[0] != "{":
            raise Exception(tx_info)
        return await self.tx_api.send_tx(tx_type=tx_type, tx_info=tx_info)

    async def send_tx_batch(self, tx_types: List[StrictInt], tx_infos: List[str]) -> RespSendTxBatch:
        if len(tx_types) != len(tx_infos):
            raise Exception("Tx types and tx infos must be of same length")
        if len(tx_types) == 0:
            raise Exception("Empty tx types and tx infos")

        if tx_infos[0][0] != "{":
            raise Exception(tx_infos)
        return await self.tx_api.send_tx_batch(tx_types=json.dumps(tx_types), tx_infos=json.dumps(tx_infos))

    async def close(self):
        await self.api_client.close()

    @staticmethod
    def are_keys_equal(key1, key2) -> bool:
        start_index1, start_index2 = 0, 0
        if key1.startswith("0x"):
            start_index1 = 2
        if key2.startswith("0x"):
            start_index2 = 2
        return key1[start_index1:] == key2[start_index2:]
