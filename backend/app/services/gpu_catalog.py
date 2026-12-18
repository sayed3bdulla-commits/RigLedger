"""The graphics cards the market page follows, with what NVIDIA publishes about each.

`tdp_w` is NVIDIA's board power at full load; a card under a renter's load is usually near it.
`msrp_usd` is NVIDIA's launch price for the US, never a market price; it's left empty where NVIDIA
publishes none (data-centre cards are sold by quote). The owner can set a real price per card.
`names` are how each marketplace spells the card, as seen in their own replies.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Card:
    key: str
    name: str
    generation: str  # "20", "30", "40", "50", or "pro" for workstation and data-centre cards
    vram_gb: str
    tdp_w: int
    msrp_usd: int | None
    launched: str  # YYYY-MM
    clore: tuple[str, ...] = ()
    vast: tuple[str, ...] = ()
    runpod: tuple[str, ...] = ()
    server: bool = field(default=False)


def _gf(name: str) -> tuple[str, ...]:
    return (f"NVIDIA GeForce {name}",)


CARDS: tuple[Card, ...] = (
    Card(
        "rtx2080ti",
        "RTX 2080 Ti",
        "20",
        "11",
        250,
        999,
        "2018-09",
        ("RTX 2080 Ti",),
        ("RTX 2080 Ti",),
    ),
    Card("rtx3060", "RTX 3060", "30", "12", 170, 329, "2021-02", ("RTX 3060",), ("RTX 3060",)),
    Card(
        "rtx3060ti",
        "RTX 3060 Ti",
        "30",
        "8",
        200,
        399,
        "2020-12",
        ("RTX 3060 Ti",),
        ("RTX 3060 Ti",),
    ),
    Card(
        "rtx3070",
        "RTX 3070",
        "30",
        "8",
        220,
        499,
        "2020-10",
        ("RTX 3070",),
        ("RTX 3070",),
        _gf("RTX 3070"),
    ),
    Card(
        "rtx3070ti",
        "RTX 3070 Ti",
        "30",
        "8",
        290,
        599,
        "2021-06",
        ("RTX 3070 Ti",),
        ("RTX 3070 Ti",),
    ),
    Card(
        "rtx3080",
        "RTX 3080",
        "30",
        "10",
        320,
        699,
        "2020-09",
        ("RTX 3080",),
        ("RTX 3080",),
        _gf("RTX 3080"),
    ),
    Card(
        "rtx3080ti",
        "RTX 3080 Ti",
        "30",
        "12",
        350,
        1199,
        "2021-06",
        ("RTX 3080 Ti",),
        ("RTX 3080 Ti",),
        _gf("RTX 3080 Ti"),
    ),
    Card(
        "rtx3090",
        "RTX 3090",
        "30",
        "24",
        350,
        1499,
        "2020-09",
        ("RTX 3090",),
        ("RTX 3090",),
        _gf("RTX 3090"),
    ),
    Card(
        "rtx3090ti",
        "RTX 3090 Ti",
        "30",
        "24",
        450,
        1999,
        "2022-03",
        ("RTX 3090 Ti",),
        ("RTX 3090 Ti",),
        _gf("RTX 3090 Ti"),
    ),
    Card("rtx4060", "RTX 4060", "40", "8", 115, 299, "2023-06", ("RTX 4060",), ("RTX 4060",)),
    Card(
        "rtx4060ti",
        "RTX 4060 Ti",
        "40",
        "8/16",
        165,
        399,
        "2023-05",
        ("RTX 4060 Ti",),
        ("RTX 4060 Ti",),
    ),
    Card("rtx4070", "RTX 4070", "40", "12", 200, 599, "2023-04", ("RTX 4070",), ("RTX 4070",)),
    Card(
        "rtx4070s",
        "RTX 4070 SUPER",
        "40",
        "12",
        220,
        599,
        "2024-01",
        ("RTX 4070 SUPER",),
        ("RTX 4070S",),
    ),
    Card(
        "rtx4070ti",
        "RTX 4070 Ti",
        "40",
        "12",
        285,
        799,
        "2023-01",
        ("RTX 4070 Ti",),
        ("RTX 4070 Ti",),
        _gf("RTX 4070 Ti"),
    ),
    Card(
        "rtx4070tis",
        "RTX 4070 Ti SUPER",
        "40",
        "16",
        285,
        799,
        "2024-01",
        ("RTX 4070 Ti SUPER",),
        ("RTX 4070S Ti",),
    ),
    Card(
        "rtx4080",
        "RTX 4080",
        "40",
        "16",
        320,
        1199,
        "2022-11",
        ("RTX 4080",),
        ("RTX 4080",),
        _gf("RTX 4080"),
    ),
    Card(
        "rtx4080s",
        "RTX 4080 SUPER",
        "40",
        "16",
        320,
        999,
        "2024-01",
        ("RTX 4080 SUPER",),
        ("RTX 4080S",),
        _gf("RTX 4080 SUPER"),
    ),
    Card(
        "rtx4090",
        "RTX 4090",
        "40",
        "24",
        450,
        1599,
        "2022-10",
        ("RTX 4090",),
        ("RTX 4090",),
        _gf("RTX 4090"),
    ),
    Card("rtx5060", "RTX 5060", "50", "8", 145, 299, "2025-05", ("RTX 5060",), ("RTX 5060",)),
    Card(
        "rtx5060ti",
        "RTX 5060 Ti",
        "50",
        "8/16",
        180,
        429,
        "2025-04",
        ("RTX 5060 Ti",),
        ("RTX 5060 Ti",),
    ),
    Card("rtx5070", "RTX 5070", "50", "12", 250, 549, "2025-03", ("RTX 5070",), ("RTX 5070",)),
    Card(
        "rtx5070ti",
        "RTX 5070 Ti",
        "50",
        "16",
        300,
        749,
        "2025-02",
        ("RTX 5070 Ti",),
        ("RTX 5070 Ti",),
    ),
    Card(
        "rtx5080",
        "RTX 5080",
        "50",
        "16",
        360,
        999,
        "2025-01",
        ("RTX 5080",),
        ("RTX 5080",),
        _gf("RTX 5080"),
    ),
    Card(
        "rtx5090",
        "RTX 5090",
        "50",
        "32",
        575,
        1999,
        "2025-01",
        ("RTX 5090",),
        ("RTX 5090",),
        _gf("RTX 5090"),
    ),
    Card(
        "rtxa4000",
        "RTX A4000",
        "pro",
        "16",
        140,
        1000,
        "2021-04",
        ("RTX A4000",),
        ("RTX A4000",),
        ("NVIDIA RTX A4000",),
    ),
    Card(
        "rtxa5000",
        "RTX A5000",
        "pro",
        "24",
        230,
        2250,
        "2021-04",
        ("RTX A5000",),
        ("RTX A5000",),
        ("NVIDIA RTX A5000",),
    ),
    Card(
        "rtxa6000",
        "RTX A6000",
        "pro",
        "48",
        300,
        4650,
        "2020-10",
        ("RTX A6000",),
        ("RTX A6000",),
        ("NVIDIA RTX A6000",),
    ),
    Card(
        "rtx6000ada",
        "RTX 6000 Ada",
        "pro",
        "48",
        300,
        6800,
        "2022-12",
        ("RTX 6000 Ada Generation",),
        ("RTX 6000Ada",),
        ("NVIDIA RTX 6000 Ada Generation",),
    ),
    Card(
        "rtxpro6000",
        "RTX PRO 6000 Blackwell",
        "pro",
        "96",
        600,
        None,
        "2025-04",
        (
            "RTX PRO 6000 Blackwell Workstation Edition",
            "RTX PRO 6000 Blackwell MaxQ Workstation Edition",
        ),
        ("RTX PRO 6000 WS", "RTX PRO 6000 Max-Q", "RTX PRO 6000 S"),
        (
            "NVIDIA RTX PRO 6000 Blackwell Workstation Edition",
            "NVIDIA RTX PRO 6000 Blackwell Server Edition",
        ),
        server=True,
    ),
    Card(
        "v100",
        "Tesla V100",
        "pro",
        "16/32",
        300,
        None,
        "2017-06",
        ("Tesla V100SXM232GB", "Tesla V100SXM216GB", "Tesla V100PCIE32GB", "Tesla V100SPCIE32GB"),
        ("Tesla V100",),
        ("Tesla V100-SXM2-16GB", "Tesla V100-PCIE-16GB"),
        server=True,
    ),
    Card(
        "a40", "A40", "pro", "48", 300, None, "2020-10", (), ("A40",), ("NVIDIA A40",), server=True
    ),
    Card(
        "a100",
        "A100",
        "pro",
        "40/80",
        400,
        None,
        "2020-05",
        ("A100SXM440GB", "A100 80GB PCIe"),
        ("A100 PCIE", "A100 SXM4"),
        ("NVIDIA A100 80GB PCIe", "NVIDIA A100-SXM4-80GB", "NVIDIA A100-SXM4-40GB"),
        server=True,
    ),
    Card("l4", "L4", "pro", "24", 72, None, "2023-03", (), ("L4",), ("NVIDIA L4",), server=True),
    Card(
        "l40s",
        "L40S",
        "pro",
        "48",
        350,
        None,
        "2023-08",
        ("L40S",),
        ("L40S",),
        ("NVIDIA L40S",),
        server=True,
    ),
    Card(
        "h100",
        "H100",
        "pro",
        "80",
        700,
        None,
        "2022-09",
        (),
        ("H100 SXM", "H100 PCIE"),
        ("NVIDIA H100 80GB HBM3", "NVIDIA H100 PCIe"),
        server=True,
    ),
    Card(
        "h100nvl",
        "H100 NVL",
        "pro",
        "94",
        400,
        None,
        "2023-03",
        ("H100 NVL",),
        ("H100 NVL",),
        ("NVIDIA H100 NVL",),
        server=True,
    ),
    Card(
        "h200",
        "H200",
        "pro",
        "141",
        700,
        None,
        "2024-11",
        (),
        ("H200",),
        ("NVIDIA H200",),
        server=True,
    ),
)

BY_KEY = {c.key: c for c in CARDS}


# Names on the platforms added later, kept apart so the table above stays readable.
EXTRA_NAMES: dict[str, dict[str, str]] = {
    # Akash's console API: lower-case model names, one per memory size and interface.
    "akash": {
        **{c.key: c.key for c in CARDS if c.key.startswith("rtx") and c.key[3].isdigit()},
        "a4000": "rtxa4000",
        "a5000": "rtxa5000",
        "a6000": "rtxa6000",
        "rtx6000ada": "rtx6000ada",
        "pro6000se": "rtxpro6000",
        "pro6000we": "rtxpro6000",
        "v100": "v100",
        "a40": "a40",
        "a100": "a100",
        "l4": "l4",
        "l40s": "l40s",
        "h100": "h100",
        "h100nvl": "h100nvl",
        "h200": "h200",
    },
    # Verda's price list, as its instance types describe the card (after "1x ").
    "verda": {
        "Tesla V100 16GB": "v100",
        "A100 SXM4 40GB": "a100",
        "A100 SXM4 80GB": "a100",
        "L40S 48GB": "l40s",
        "RTX A6000 48GB": "rtxa6000",
        "RTX 6000 Ada 48GB": "rtx6000ada",
        "RTX PRO 6000 96GB": "rtxpro6000",
        "H100 SXM5 80GB": "h100",
        "H200 SXM5 141GB": "h200",
    },
    # SimplePod's market list, as its listings spell the card.
    "simplepod": {
        **{c.name: c.key for c in CARDS if c.key.startswith("rtx") and c.key[3].isdigit()},
        "RTX 4070 S": "rtx4070s",
        "RTX 4070 Ti S": "rtx4070tis",
        "RTX 4080 S": "rtx4080s",
        "RTX PRO 6000 Blackwell": "rtxpro6000",
        "Tesla V100-PCIE-16GB": "v100",
        "Tesla V100-SXM2-32GB": "v100",
        "Tesla V100-SXM2-16GB": "v100",
        "A100-SXM4-40GB": "a100",
        "A100-PCIE-40GB": "a100",
        "A100-SXM4-80GB": "a100",
        "A100-PCIE-80GB": "a100",
        "RTX A4000": "rtxa4000",
        "RTX A5000": "rtxa5000",
        "RTX A6000": "rtxa6000",
        "L40S": "l40s",
        "H100": "h100",
    },
}


def by_platform_name(platform: str) -> dict[str, str]:
    """{name as that platform writes it: card key}."""
    extra = EXTRA_NAMES.get(platform, {})
    return {**{name: c.key for c in CARDS for name in getattr(c, platform, ())}, **extra}


def nosana_card(slug: str) -> str | None:
    """Nosana market slugs: 'nvidia-3090', 'nvidia-3090-community', 'zephyr-skyline-4090',
    'nvidia-a100-80gb'. Markets of several cards together ('pro6000-6x', '8x-a5000') say nothing
    about one card, so they're left out."""
    s = slug.lower()
    if "-6x" in s or "8x-" in s or "-2x" in s or "4x-" in s:
        return None
    for token, key in (
        ("6000-ada", "rtx6000ada"),
        ("pro6000", "rtxpro6000"),
        ("pro-6000", "rtxpro6000"),
        ("a100", "a100"),
        ("h100", "h100"),
        ("h200", "h200"),
        ("a6000", "rtxa6000"),
        ("a5000", "rtxa5000"),
        ("a4000", "rtxa4000"),
        ("l40s", "l40s"),
        ("a40", "a40"),
    ):
        if token in s:
            return key
    for digits in (
        "3060",
        "3070",
        "3080",
        "3090",
        "4060",
        "4070",
        "4080",
        "4090",
        "5060",
        "5070",
        "5080",
        "5090",
    ):
        if f"-{digits}" in s or s.endswith(digits):
            return f"rtx{digits}"
    return None
