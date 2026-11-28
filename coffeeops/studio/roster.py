"""Operating week for the two fictional demo stores. Times are minutes after midnight."""

STORES = (
    ("禾岸咖啡", "河套店", ("林可", "陈晓", "陆遥", "许晴", "韩青", "叶舟", "顾宁", "丁夏"), "唐悦"),
    ("栖桥咖啡", "口岸店", ("周宁", "赵禾", "罗川", "陶然", "方桐", "宋雨", "温遥", "杨帆"), "沈岚"),
)
SERVICE_BLOCKS = ((480, 780), (780, 1080), (1080, 1320))
MANAGER_VISITS = ((540, 720), (840, 1020), (1080, 1260))

# Each pair staffs coffee and checkout. The seventh index is available for relief.
# The eighth team member is off. The second store starts at a different point.
ROTATION = (
    ((0, 3), (1, 4), (2, 5), 6),
    ((1, 4), (2, 6), (5, 3), 0),
    ((2, 5), (0, 3), (6, 4), 7),
    ((5, 3), (1, 7), (0, 6), 4),
    ((6, 4), (2, 5), (1, 7), 3),
    ((7, 6), (0, 4), (2, 3), 1),
    ((1, 7), (5, 3), (0, 4), 2),
)
SKILLS = {
    "咖啡师": "咖啡师,饮品制作,设备清洁",
    "收银": "收银,点单结算,取餐交付",
    "机动伙伴": "咖啡师,收银,饮品制作,点单结算",
    "店长": "店长,收银,门店巡检,交接盘点",
}


def register(db, name, store, old_store, position):
    existing = db.execute("SELECT id FROM staff WHERE name=? AND store IN (?,?)",
                          (name, old_store, store)).fetchone()
    if existing:
        db.execute("UPDATE staff SET store=?, position=?, skills=? WHERE id=?",
                   (store, position, SKILLS[position], existing["id"]))
        return existing["id"]
    return db.execute("INSERT INTO staff (name,store,position,skills) VALUES (?,?,?,?)",
                      (name, store, position, SKILLS[position])).lastrowid


def install_roster(db):
    db.execute("UPDATE shifts SET archived=1")
    managers = []
    for store_index, (store, old_store, names, manager_name) in enumerate(STORES):
        positions = ["咖啡师"] * 3 + ["收银"] * 2 + ["机动伙伴"] * 3
        team = [register(db, name, store, old_store, position)
                for name, position in zip(names, positions)]
        managers.append(register(db, manager_name, store, old_store, "店长"))
        for day in range(7):
            rotation = ROTATION[(day + 3 * store_index) % 7]
            for block, pair in zip(SERVICE_BLOCKS, rotation[:3]):
                for role, index in zip(("咖啡师", "收银"), pair):
                    add_shift(db, store, day, block, role, team[index])
                    available(db, team[index], day, (480, 1320))
            # The unassigned relief worker has declared availability for one block.
            reserve_block = SERVICE_BLOCKS[(day + store_index) % 3]
            available(db, team[rotation[3]], day, reserve_block)

    for day in range(7):
        for index, (store, _, _, _) in enumerate(STORES):
            manager = managers[index]
            visit = MANAGER_VISITS[day % 3]
            if day >= 5:
                # Saturday and Sunday alternate the duty manager between both stores.
                manager = managers[day - 5]
                visit = MANAGER_VISITS[index]
            add_shift(db, store, day, visit, "店长", manager)
            available(db, manager, day, (480, 1320))


def add_shift(db, store, day, block, role, employee):
    db.execute("INSERT INTO shifts (store,day,start,end,role,staff_id) VALUES (?,?,?,?,?,?)",
               (store, day, *block, role, employee))


def available(db, employee, day, block):
    db.execute("INSERT OR IGNORE INTO roster_availability VALUES (?,?,?,?)",
               (employee, day, *block))
