"""
Unsigned transaction builders.

These functions only ABI-encode calldata. Nothing here holds keys or signs: every
transaction is handed to the user's own wallet, which is the sole point of consent.
"""
from decimal import Decimal, ROUND_DOWN

from eth_abi import encode
from eth_utils import is_address, keccak, to_checksum_address
from pydantic import BaseModel

from src.lending.networks import ChainDeployment

MAX_UINT256 = 2**256 - 1
# CCTP V2 finality thresholds: 2000 = standard (hard finality, no fee), 1000 = fast (fee applies).
CCTP_FINALITY_STANDARD = 2000
ZERO_BYTES32 = b"\x00" * 32


class UnsignedTx(BaseModel):
    chain_id: int
    to: str
    data: str
    value: str = "0x0"


def _selector(signature: str) -> bytes:
    return keccak(text=signature)[:4]


def _calldata(signature: str, types: list[str], args: list) -> str:
    return "0x" + (_selector(signature) + encode(types, args)).hex()


def normalize_address(address: str) -> str:
    if not isinstance(address, str) or not is_address(address):
        raise ValueError(f"Invalid EVM address: {address!r}")
    return to_checksum_address(address)


def to_base_units(amount: float | str | Decimal, decimals: int = 6) -> int:
    """Converts a human amount (e.g. 25.5 USDC) into integer token units, rounding down."""
    value = Decimal(str(amount))
    if value <= 0:
        raise ValueError("Amount must be greater than zero.")
    units = (value * (Decimal(10) ** decimals)).quantize(Decimal(1), rounding=ROUND_DOWN)
    if units <= 0:
        raise ValueError("Amount is below the token's smallest unit.")
    return int(units)


def from_base_units(units: int, decimals: int = 6) -> float:
    return float(Decimal(units) / (Decimal(10) ** decimals))


def address_to_bytes32(address: str) -> bytes:
    return bytes.fromhex(normalize_address(address)[2:]).rjust(32, b"\x00")


# ─── ERC-20 ───

def build_approve(dep: ChainDeployment, spender: str, amount_units: int) -> UnsignedTx:
    return UnsignedTx(
        chain_id=dep.chain_id,
        to=dep.usdc,
        data=_calldata("approve(address,uint256)", ["address", "uint256"], [normalize_address(spender), amount_units]),
    )


# ─── Lending markets ───

def build_supply(dep: ChainDeployment, wallet: str, amount_units: int) -> UnsignedTx:
    market = dep.market
    if market.protocol == "aave-v3":
        data = _calldata(
            "supply(address,uint256,address,uint16)",
            ["address", "uint256", "address", "uint16"],
            [dep.usdc, amount_units, normalize_address(wallet), 0],
        )
    else:
        data = _calldata("supply(address,uint256)", ["address", "uint256"], [dep.usdc, amount_units])
    return UnsignedTx(chain_id=dep.chain_id, to=market.address, data=data)


def build_withdraw(dep: ChainDeployment, wallet: str, amount_units: int | None) -> UnsignedTx:
    """amount_units=None withdraws the full balance including all accrued interest."""
    market = dep.market
    units = MAX_UINT256 if amount_units is None else amount_units
    if market.protocol == "aave-v3":
        data = _calldata(
            "withdraw(address,uint256,address)",
            ["address", "uint256", "address"],
            [dep.usdc, units, normalize_address(wallet)],
        )
    else:
        # Comet treats uint256.max as "withdraw entire base balance".
        data = _calldata("withdraw(address,uint256)", ["address", "uint256"], [dep.usdc, units])
    return UnsignedTx(chain_id=dep.chain_id, to=market.address, data=data)


# ─── Circle CCTP V2 ───

def build_deposit_for_burn(
    source: ChainDeployment,
    destination: ChainDeployment,
    recipient: str,
    amount_units: int,
    max_fee_units: int = 0,
) -> UnsignedTx:
    data = _calldata(
        "depositForBurn(uint256,uint32,bytes32,address,bytes32,uint256,uint32)",
        ["uint256", "uint32", "bytes32", "address", "bytes32", "uint256", "uint32"],
        [
            amount_units,
            destination.cctp_domain,
            address_to_bytes32(recipient),
            source.usdc,
            ZERO_BYTES32,  # destinationCaller: anyone may relay the mint
            max_fee_units,
            CCTP_FINALITY_STANDARD,
        ],
    )
    return UnsignedTx(chain_id=source.chain_id, to=source.token_messenger, data=data)


def build_receive_message(destination: ChainDeployment, message_hex: str, attestation_hex: str) -> UnsignedTx:
    data = _calldata(
        "receiveMessage(bytes,bytes)",
        ["bytes", "bytes"],
        [bytes.fromhex(message_hex.removeprefix("0x")), bytes.fromhex(attestation_hex.removeprefix("0x"))],
    )
    return UnsignedTx(chain_id=destination.chain_id, to=destination.message_transmitter, data=data)
