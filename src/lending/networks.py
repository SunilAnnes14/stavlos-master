"""
Network registry for executable stablecoin routes.

Every address below was verified on-chain (eth_getCode / getReserveData / baseToken)
before being added. Deployments are keyed by the canonical chain name used by the
yield analytics ("Ethereum", "Arbitrum", ...), so the agent's best-chain pick maps
directly onto an executable deployment. In testnet mode each canonical chain maps
onto its Sepolia counterpart.

Only Circle-issued USDC is executable: it is the one stablecoin that CCTP can move
natively between chains (burn on source, mint on destination, no wrapped IOUs).
"""
from dataclasses import dataclass
import os
from typing import Literal

NetworkMode = Literal["testnet", "mainnet"]
LendingProtocol = Literal["aave-v3", "compound-v3"]


@dataclass(frozen=True)
class LendingMarket:
    protocol: LendingProtocol
    # Aave: the Pool contract. Compound: the Comet (cUSDCv3) proxy.
    address: str
    # Token whose balanceOf(user) is the supplied balance including accrued interest.
    # Aave: the aToken. Compound: the Comet itself.
    receipt_token: str


@dataclass(frozen=True)
class ChainDeployment:
    key: str  # canonical chain name used by the analytics layer
    display_name: str
    chain_id: int
    rpc_url: str
    explorer_url: str
    native_symbol: str
    usdc: str
    cctp_domain: int
    token_messenger: str
    message_transmitter: str
    market: LendingMarket
    testnet: bool
    usdc_decimals: int = 6


# CCTP V2 uses the same contract addresses on every EVM chain within an environment.
_CCTP_V2_TESTNET = {
    "token_messenger": "0x8FE6B999Dc680CcFDD5Bf7EB0974218be2542DAA",
    "message_transmitter": "0xE737e5cEBEEBa77EFE34D4aa090756590b1CE275",
}
_CCTP_V2_MAINNET = {
    "token_messenger": "0x28b5a0e9C621a5BadaA536219b3a228C8168cf5d",
    "message_transmitter": "0x81D40F21F12A8F0E3252Bccb954D722d4c464B64",
}

IRIS_API_URL: dict[NetworkMode, str] = {
    "testnet": "https://iris-api-sandbox.circle.com",
    "mainnet": "https://iris-api.circle.com",
}

_TESTNET_DEPLOYMENTS = [
    ChainDeployment(
        key="Ethereum",
        display_name="Ethereum Sepolia",
        chain_id=11155111,
        rpc_url="https://ethereum-sepolia-rpc.publicnode.com",
        explorer_url="https://sepolia.etherscan.io",
        native_symbol="ETH",
        usdc="0x1c7D4B196Cb0C7B01d743Fbc6116a902379C7238",
        cctp_domain=0,
        # Aave's Sepolia market only lists its own faucet USDC, so Circle USDC
        # (the token CCTP mints) is lent through Compound III instead.
        market=LendingMarket(
            protocol="compound-v3",
            address="0xAec1F48e02Cfb822Be958B68C7957156EB3F0b6e",
            receipt_token="0xAec1F48e02Cfb822Be958B68C7957156EB3F0b6e",
        ),
        testnet=True,
        **_CCTP_V2_TESTNET,
    ),
    ChainDeployment(
        key="Arbitrum",
        display_name="Arbitrum Sepolia",
        chain_id=421614,
        rpc_url="https://sepolia-rollup.arbitrum.io/rpc",
        explorer_url="https://sepolia.arbiscan.io",
        native_symbol="ETH",
        usdc="0x75faf114eafb1BDbe2F0316DF893fd58CE46AA4d",
        cctp_domain=3,
        market=LendingMarket(
            protocol="aave-v3",
            address="0xBfC91D59fdAA134A4ED45f7B584cAf96D7792Eff",
            receipt_token="0x460b97BD498E1157530AEb3086301d5225b91216",
        ),
        testnet=True,
        **_CCTP_V2_TESTNET,
    ),
    ChainDeployment(
        key="Optimism",
        display_name="OP Sepolia",
        chain_id=11155420,
        rpc_url="https://sepolia.optimism.io",
        explorer_url="https://sepolia-optimism.etherscan.io",
        native_symbol="ETH",
        usdc="0x5fd84259d66Cd46123540766Be93DFE6D43130D7",
        cctp_domain=2,
        market=LendingMarket(
            protocol="aave-v3",
            address="0xb50201558B00496A145fE76f7424749556E326D8",
            receipt_token="0xa818F1B57c201E092C4A2017A91815034326Efd1",
        ),
        testnet=True,
        **_CCTP_V2_TESTNET,
    ),
    ChainDeployment(
        key="Base",
        display_name="Base Sepolia",
        chain_id=84532,
        rpc_url="https://sepolia.base.org",
        explorer_url="https://sepolia.basescan.org",
        native_symbol="ETH",
        usdc="0x036CbD53842c5426634e7929541eC2318f3dCF7e",
        cctp_domain=6,
        market=LendingMarket(
            protocol="aave-v3",
            address="0x07eA79F68B2B3df564D0A34F8e19D9B1e339814b",
            receipt_token="0xf53B60F4006cab2b3C4688ce41fD5362427A2A66",
        ),
        testnet=True,
        **_CCTP_V2_TESTNET,
    ),
]

_MAINNET_DEPLOYMENTS = [
    ChainDeployment(
        key="Ethereum",
        display_name="Ethereum",
        chain_id=1,
        rpc_url="https://eth.drpc.org",
        explorer_url="https://etherscan.io",
        native_symbol="ETH",
        usdc="0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48",
        cctp_domain=0,
        market=LendingMarket(
            protocol="aave-v3",
            address="0x87870Bca3F3fD6335C3F4ce8392D69350B4fA4E2",
            receipt_token="0x98C23E9d8f34FEFb1B7BD6a91B7FF122F4e16F5c",
        ),
        testnet=False,
        **_CCTP_V2_MAINNET,
    ),
    ChainDeployment(
        key="Arbitrum",
        display_name="Arbitrum One",
        chain_id=42161,
        rpc_url="https://arb1.arbitrum.io/rpc",
        explorer_url="https://arbiscan.io",
        native_symbol="ETH",
        usdc="0xaf88d065e77c8cC2239327C5EDb3A432268e5831",
        cctp_domain=3,
        market=LendingMarket(
            protocol="aave-v3",
            address="0x794a61358D6845594F94dc1DB02A252b5b4814aD",
            receipt_token="0x724dc807b04555b71ed48a6896b6F41593b8C637",
        ),
        testnet=False,
        **_CCTP_V2_MAINNET,
    ),
    ChainDeployment(
        key="Optimism",
        display_name="OP Mainnet",
        chain_id=10,
        rpc_url="https://mainnet.optimism.io",
        explorer_url="https://optimistic.etherscan.io",
        native_symbol="ETH",
        usdc="0x0b2C639c533813f4Aa9D7837CAf62653d097Ff85",
        cctp_domain=2,
        market=LendingMarket(
            protocol="aave-v3",
            address="0x794a61358D6845594F94dc1DB02A252b5b4814aD",
            receipt_token="0x38d693cE1dF5AaDF7bC62595A37D667aD57922e5",
        ),
        testnet=False,
        **_CCTP_V2_MAINNET,
    ),
    ChainDeployment(
        key="Base",
        display_name="Base",
        chain_id=8453,
        rpc_url="https://mainnet.base.org",
        explorer_url="https://basescan.org",
        native_symbol="ETH",
        usdc="0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
        cctp_domain=6,
        market=LendingMarket(
            protocol="aave-v3",
            address="0xA238Dd80C259a72e81d7e4664a9801593F98d1c5",
            receipt_token="0x4e65fE4DbA92790696d040ac24Aa414708F5c0AB",
        ),
        testnet=False,
        **_CCTP_V2_MAINNET,
    ),
]


def get_network_mode() -> NetworkMode:
    mode = os.getenv("STAVLOS_NETWORK_MODE", "testnet").strip().lower()
    return "mainnet" if mode == "mainnet" else "testnet"


def _with_rpc_override(dep: ChainDeployment) -> ChainDeployment:
    override = os.getenv(f"STAVLOS_RPC_{dep.key.upper()}")
    if not override:
        return dep
    from dataclasses import replace

    return replace(dep, rpc_url=override)


def list_deployments(mode: NetworkMode | None = None) -> list[ChainDeployment]:
    mode = mode or get_network_mode()
    base = _MAINNET_DEPLOYMENTS if mode == "mainnet" else _TESTNET_DEPLOYMENTS
    return [_with_rpc_override(d) for d in base]


class UnsupportedChainError(ValueError):
    pass


def get_deployment(chain: str, mode: NetworkMode | None = None) -> ChainDeployment:
    """Resolves a chain by canonical key, display name, or chain id (case-insensitive)."""
    needle = chain.strip().lower()
    for dep in list_deployments(mode):
        if needle in (dep.key.lower(), dep.display_name.lower(), str(dep.chain_id)):
            return dep
    supported = ", ".join(d.key for d in list_deployments(mode))
    raise UnsupportedChainError(
        f"'{chain}' has no executable USDC route. Supported chains: {supported}."
    )


def get_deployment_by_chain_id(chain_id: int) -> ChainDeployment:
    return get_deployment(str(chain_id))


def is_executable_chain(chain: str) -> bool:
    try:
        get_deployment(chain)
        return True
    except UnsupportedChainError:
        return False
