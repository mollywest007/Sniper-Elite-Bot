import asyncio
import json
from decimal import Decimal, InvalidOperation, ROUND_DOWN

import httpx
from solana.rpc.async_api import AsyncClient
from solana.rpc.models import TxOpts
from solders.keypair import Keypair
from solders.pubkey import Pubkey
from solders.system_program import TransferParams, transfer
from solders.transaction import Transaction

from .config import BOT_WALLET_ADDRESS, BOT_WALLET_PRIVATE_KEY
from .logger import logger

SOLANA_RPC = "https://api.mainnet-beta.solana.com"
LAMPORTS_PER_SOL = 1_000_000_000
_client: httpx.AsyncClient | None = None


class WalletTransferError(RuntimeError):
    """Raised when a signed SOL transfer cannot be submitted."""


class DepositVerificationUnavailable(RuntimeError):
    """Raised when the Solana RPC cannot be reached to verify a deposit."""


def _http_client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(
            timeout=httpx.Timeout(4.0, connect=1.5),
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
        )
    return _client


async def close_http_client() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


async def fetch_sol_balance(address: str) -> float | None:
    """Fetch the real SOL balance of a wallet from Solana mainnet RPC.
    Returns balance in SOL, or None if the request failed.
    """
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "getBalance",
        "params": [address, {"commitment": "confirmed"}],
    }
    try:
        resp = await _http_client().post(SOLANA_RPC, json=payload)
        if resp.status_code != 200:
            logger.warning("Solana RPC returned %s for %s", resp.status_code, address)
            return None
        data = resp.json()
        lamports = data.get("result", {}).get("value")
        if lamports is None:
            logger.warning("Solana RPC missing value for %s: %s", address, data)
            return None
        return lamports / LAMPORTS_PER_SOL
    except Exception as exc:
        logger.error("Solana RPC error for %s: %s", address, exc)
        return None


async def fetch_deposit(
    signature: str, destination_address: str
) -> float | None:
    """Return the SOL received by the shared wallet in a confirmed transaction."""
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "getTransaction",
        "params": [
            signature,
            {
                "encoding": "jsonParsed",
                "commitment": "confirmed",
                "maxSupportedTransactionVersion": 0,
            },
        ],
    }
    short_signature = f"{signature[:8]}...{signature[-8:]}"
    last_rpc_failure: str | None = None
    for attempt in range(3):
        try:
            resp = await _http_client().post(
                SOLANA_RPC,
                json=payload,
                timeout=httpx.Timeout(8.0, connect=3.0),
            )
            if resp.status_code != 200:
                logger.warning(
                    "Deposit lookup returned HTTP %s for %s",
                    resp.status_code,
                    short_signature,
                )
                if resp.status_code == 429 or resp.status_code >= 500:
                    last_rpc_failure = f"HTTP {resp.status_code}"
                else:
                    return None
            else:
                last_rpc_failure = None
                data = resp.json()
                if data.get("error"):
                    error = data["error"]
                    logger.warning(
                        "Deposit lookup RPC error for %s: %s",
                        short_signature,
                        error.get("message", "unknown RPC error"),
                    )
                    return None
                else:
                    result = data.get("result")
                    if not result:
                        logger.info(
                            "Deposit transaction %s is not visible yet (attempt %d)",
                            short_signature,
                            attempt + 1,
                        )
                    elif result.get("meta", {}).get("err") is not None:
                        logger.info(
                            "Deposit transaction %s failed on-chain",
                            short_signature,
                        )
                        return None
                    else:
                        signatures = result.get("transaction", {}).get("signatures", [])
                        if signature not in signatures:
                            logger.warning(
                                "Deposit response did not match requested signature %s",
                                short_signature,
                            )
                            return None
                        account_keys = result.get("transaction", {}).get(
                            "message", {}
                        ).get("accountKeys", [])
                        destination_index = next(
                            (
                                index
                                for index, account in enumerate(account_keys)
                                if (
                                    account.get("pubkey")
                                    if isinstance(account, dict)
                                    else account
                                )
                                == destination_address
                            ),
                            None,
                        )
                        if destination_index is None:
                            logger.info(
                                "Deposit transaction %s did not include the deposit address",
                                short_signature,
                            )
                            return None
                        meta = result.get("meta", {})
                        pre = meta.get("preBalances", [])
                        post = meta.get("postBalances", [])
                        if destination_index >= len(pre) or destination_index >= len(post):
                            logger.warning(
                                "Deposit transaction %s has incomplete balance data",
                                short_signature,
                            )
                            return None
                        lamports = post[destination_index] - pre[destination_index]
                        if lamports <= 0:
                            logger.info(
                                "Deposit transaction %s did not increase the deposit address",
                                short_signature,
                            )
                            return None
                        return lamports / LAMPORTS_PER_SOL
        except Exception as exc:
            last_rpc_failure = type(exc).__name__
            logger.exception(
                "Solana deposit verification error for %s (%s)",
                short_signature,
                last_rpc_failure,
            )
        if attempt < 2:
            await asyncio.sleep(0.5 * (attempt + 1))
    if last_rpc_failure is not None:
        raise DepositVerificationUnavailable(
            f"Solana RPC remained unavailable ({last_rpc_failure})"
        )
    return None


def _load_signing_keypair() -> Keypair:
    encoded = BOT_WALLET_PRIVATE_KEY.strip()
    if not encoded:
        raise WalletTransferError(
            "The bot wallet signing key is not configured"
        )

    try:
        if encoded.startswith("["):
            values = json.loads(encoded)
            keypair = Keypair.from_bytes(bytes(values))
        else:
            keypair = Keypair.from_base58_string(encoded)
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise WalletTransferError(
            "The bot wallet signing key is invalid"
        ) from exc

    configured_pubkey = Pubkey.from_string(BOT_WALLET_ADDRESS)
    if keypair.pubkey() != configured_pubkey:
        raise WalletTransferError(
            "The bot wallet signing key does not match the configured address"
        )
    return keypair


async def send_sol_transfer(destination_address: str, amount_sol) -> str:
    """Submit a signed SOL transfer and return its Solana signature."""
    try:
        destination = Pubkey.from_string(destination_address)
        amount_dec = Decimal(str(amount_sol))
    except (ValueError, TypeError, InvalidOperation) as exc:
        raise WalletTransferError("Invalid withdrawal destination or amount") from exc

    lamports = int(
        (amount_dec * Decimal(LAMPORTS_PER_SOL)).to_integral_value(
            rounding=ROUND_DOWN
        )
    )
    if lamports <= 0:
        raise WalletTransferError("Withdrawal amount is too small")

    signer = _load_signing_keypair()
    client = AsyncClient(SOLANA_RPC, commitment="confirmed")
    try:
        latest = await client.get_latest_blockhash(commitment="confirmed")
        instruction = transfer(
            TransferParams(
                from_pubkey=signer.pubkey(),
                to_pubkey=destination,
                lamports=lamports,
            )
        )
        transaction = Transaction.new_signed_with_payer(
            [instruction],
            signer.pubkey(),
            [signer],
            latest.value.blockhash,
        )
        response = await client.send_raw_transaction(
            bytes(transaction),
            opts=TxOpts(
                skip_confirmation=True,
                skip_preflight=False,
                preflight_commitment="confirmed",
                last_valid_block_height=latest.value.last_valid_block_height,
            ),
        )
        signature = str(response.value)
        if not signature:
            raise WalletTransferError("Solana did not return a transaction signature")
        logger.info(
            "Submitted SOL withdrawal: destination=%s amount_lamports=%s signature=%s",
            destination_address,
            lamports,
            signature,
        )
        return signature
    except WalletTransferError:
        raise
    except Exception as exc:
        logger.error(
            "SOL withdrawal submission failed: destination=%s amount_lamports=%s error=%s",
            destination_address,
            lamports,
            exc,
        )
        raise WalletTransferError(
            "The Solana transfer could not be submitted"
        ) from exc
    finally:
        await client.close()
