"""House menu and prices for the two fictional cafés. Prices are in CNY."""

from dataclasses import dataclass, asdict


@dataclass(frozen=True)
class Coffee:
    code: str
    name: str
    family: str
    price: int
    notes: str
    method: str
    minutes: int = 0

    def public(self):
        return asdict(self)


MENU = (
    Coffee("short", "乌金短笛", "经典意式", 16, "短萃双份浓缩，可可与烤核桃尾韵。", "espresso"),
    Coffee("long", "山径长黑", "经典意式", 18, "先注热水再落浓缩，保留油脂与黑巧香。", "espresso"),
    Coffee("ice", "冰川回声", "经典意式", 19, "双份浓缩穿过冰水，清爽微苦。", "espresso"),
    Coffee("cortado", "琥珀半拍", "经典意式", 22, "浓缩与温牛奶等量相遇的小杯科尔塔多。", "espresso"),
    Coffee("flat", "白桦馥芮白", "奶咖", 24, "薄奶泡托起双份浓缩与坚果香。", "espresso"),
    Coffee("cap", "云顶卡布", "奶咖", 25, "厚奶泡、温牛奶与浓缩的经典三层口感。", "espresso"),
    Coffee("oat", "麦浪燕拿铁", "奶咖", 27, "燕麦奶的谷物甜味搭配中烘浓缩。", "espresso"),
    Coffee("mocha", "黑森林来信", "奶咖", 32, "黑巧、酸樱桃与浓缩调成热摩卡。", "espresso"),
    Coffee("osmanthus", "桂雨小巷", "奶咖", 29, "淡桂花糖浆与鲜奶，留住尾段咖啡香。", "espresso"),
    Coffee("cold", "子夜驿站", "冷萃特调", 23, "低温慢浸的原味冷萃，黑可可尾调。", "batch"),
    Coffee("citrus", "柚醒海风", "冷萃特调", 28, "预制冷萃加入西柚汁与气泡水。", "batch"),
    Coffee("tonic", "青柠电台", "冷萃特调", 30, "浓缩落入青柠汤力水，酸苦清晰。", "espresso"),
    Coffee("plum", "梅子落日", "冷萃特调", 31, "冷萃配乌梅汁，果酸之后是轻轻烟香。", "batch"),
    Coffee("affogato", "雪落可可岛", "冷萃特调", 36, "热浓缩浇在香草冰淇淋上，冷热同杯。", "espresso"),
    Coffee("filter", "日光邮差", "滤泡手冲", 21, "当日批量滤泡，焦糖甜感，适合快取。", "batch"),
    Coffee("honey", "蜜径手记", "滤泡手冲", 34, "蜜处理豆单杯手冲，黄糖与熟果风味。", "manual"),
    Coffee("tea", "山茶晨雾", "滤泡手冲", 38, "浅烘水洗豆锥杯冲煮，清透花香。", "manual"),
    Coffee("berry", "莓园慢车", "滤泡手冲", 42, "日晒豆分段注水，呈现莓果与酒香。", "manual"),
    Coffee(
        "moon", "霁月桂香虹吸", "预约限定", 58, "专席虹吸萃取，桂花冷香杯留住花香，分温品饮。", "manual", 30
    ),
    Coffee(
        "tide",
        "潮汐黑芝麻双奏",
        "预约限定",
        68,
        "同一支浓缩，一杯配黑芝麻乳，一杯配海盐奶盖。",
        "espresso",
        45,
    ),
)
BY_CODE = {coffee.code: coffee for coffee in MENU}
SPECIAL_ROLE = "专席咖啡师"
REMOTE_ROLE = "远程核单"
SPECIALISTS = (
    ("禾岸咖啡", "夏棠", (0, 1, 2, 3, 4, 5), 540, 720),
    ("栖桥咖啡", "江屿", (0, 1, 2, 3, 4, 6), 840, 1020),
)
