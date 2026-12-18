"""What the cards really cost to buy used in the US, read once on 2026-11-05.

"sold_median": PCPrice.Watch's median of real eBay sold listings over the last 90 days, with the
middle half of sales and how many sales it rests on. "lowest_offer": GPUDojo's cheapest used eBay
offer, for cards PCPrice.Watch doesn't follow; one offer, so it reads low. Neither is refreshed by
the panel: prices move, and the owner's own figure always wins.
"""

from __future__ import annotations

from dataclasses import dataclass

AS_OF = "2026-11-05"


@dataclass(frozen=True)
class Used:
    usd: int
    low: int | None
    high: int | None
    sales: int | None
    basis: str  # "sold_median" or "lowest_offer"
    source: str


USED: dict[str, Used] = {
    "rtx3060": Used(300, 275, 343, 1382, "sold_median",
                    "https://www.pcprice.watch/search/RTX3060/US/GPU"),
    "rtx3060ti": Used(297, 276, 336, 98, "sold_median",
                      "https://www.pcprice.watch/search/RTX3060TI/US/GPU"),
    "rtx3070": Used(281, 255, 307, 1230, "sold_median",
                    "https://www.pcprice.watch/search/RTX3070/US/GPU"),
    "rtx3080": Used(471, 406, 531, 266, "sold_median",
                    "https://www.pcprice.watch/search/RTX3080/US/GPU"),
    "rtx3090": Used(1503, 1375, 1607, 370, "sold_median",
                    "https://www.pcprice.watch/search/RTX3090/US/GPU"),
    "rtx4060": Used(343, 309, 373, 580, "sold_median",
                    "https://www.pcprice.watch/search/RTX4060/US/GPU"),
    "rtx4060ti": Used(472, 431, 673, 45, "sold_median",
                      "https://www.pcprice.watch/search/RTX4060TI/US/GPU"),
    "rtx4070": Used(591, 540, 673, 464, "sold_median",
                    "https://www.pcprice.watch/search/RTX4070/US/GPU"),
    "rtx4070s": Used(769, 704, 870, 32, "sold_median",
                     "https://www.pcprice.watch/search/RTX4070SUPER/US/GPU"),
    "rtx4070ti": Used(813, 753, 863, 34, "sold_median",
                      "https://www.pcprice.watch/search/RTX4070TI/US/GPU"),
    "rtx4080": Used(1103, 1004, 1253, 109, "sold_median",
                    "https://www.pcprice.watch/search/RTX4080/US/GPU"),
    "rtx4090": Used(2574, 2430, 2799, 88, "sold_median",
                    "https://www.pcprice.watch/search/RTX4090/US/GPU"),
    "rtx5060": Used(425, 382, 479, 407, "sold_median",
                    "https://www.pcprice.watch/search/RTX5060/US/GPU"),
    "rtx5060ti": Used(731, 627, 809, 84, "sold_median",
                      "https://www.pcprice.watch/search/RTX5060TI/US/GPU"),
    "rtx5070": Used(801, 721, 884, 696, "sold_median",
                    "https://www.pcprice.watch/search/RTX5070/US/GPU"),
    "rtx5070ti": Used(1404, 1318, 1482, 77, "sold_median",
                      "https://www.pcprice.watch/search/RTX5070TI/US/GPU"),
    "rtx5080": Used(1684, 1484, 1908, 330, "sold_median",
                    "https://www.pcprice.watch/search/RTX5080/US/GPU"),
    "rtx5090": Used(6537, 2762, 7326, 44, "sold_median",
                    "https://www.pcprice.watch/search/RTX5090/US/GPU"),
    "rtx2080ti": Used(305, None, None, None, "lowest_offer", "https://gpudojo.com/rtx-2080-ti"),
    "rtx3070ti": Used(320, None, None, None, "lowest_offer", "https://gpudojo.com/rtx-3070-ti"),
    "rtx3080ti": Used(560, None, None, None, "lowest_offer", "https://gpudojo.com/rtx-3080-ti"),
    "rtx3090ti": Used(1800, None, None, None, "lowest_offer", "https://gpudojo.com/rtx-3090-ti"),
    "rtx4070tis": Used(975, None, None, None, "lowest_offer",
                       "https://gpudojo.com/rtx-4070-ti-super"),
    "rtx4080s": Used(1220, None, None, None, "lowest_offer", "https://gpudojo.com/rtx-4080-super"),
    "v100": Used(910, None, None, None, "lowest_offer", "https://gpudojo.com/tesla-v100"),
}
