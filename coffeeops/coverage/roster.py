"""演示周的岗位、出勤窗口和高峰短班。时间单位为自零点起的分钟。"""

SENIOR = "资深咖啡师"
PART_TIME = "兼职咖啡师"
MANAGER = "店长"
SERVICE_BLOCKS = ((390, 900), (600, 1110), (810, 1350))
BREAKS = ((600, 630), (870, 900), (960, 1020))
PEAKS = (("早高峰", 450, 570), ("午高峰", 690, 810), ("晚高峰", 1020, 1140))
MANAGER_VISITS = ((540, 720), (840, 1020), (1080, 1260))

# Stores are paired for weekend manager visits. All employee names are fictional.
STORES = (
    ("南山店", ("林可", "陈晓", "陆遥", "程嘉", "何安"),
     ("许晴", "韩青", "叶舟", "顾宁", "丁夏", "方可", "郑星"), "唐悦"),
    ("福田店", ("周宁", "赵禾", "罗川", "李沐", "邓微"),
     ("陶然", "方桐", "宋雨", "温遥", "杨帆", "江迟", "石竹"), "沈岚"),
    ("罗湖店", ("周以恒", "曹思源", "魏佳音", "谢云舒", "冯子昂"),
     ("余晚秋", "苏芷涵", "钟亦凡", "何映雪", "梁夏至", "彭嘉树", "朱慕青"), "乔书远"),
    ("盐田店", ("谭雪松", "高欣宜", "蒋星河", "沈以柔", "郭晨风"),
     ("梁佳桐", "黄可欣", "林子墨", "许念慈", "李泊言", "邵若水", "郑明心"), "姜语辰"),
    ("宝安店", ("陈景行", "秦舒月", "章文清", "蓝知秋", "袁海川"),
     ("徐嘉禾", "陈乐知", "温初阳", "齐天宇", "马小满", "钱向晚", "叶明溪"), "杜景明"),
    ("光明店", ("罗锦城", "汪思齐", "彭修远", "夏云歌", "吴梦晨"),
     ("顾清和", "杨星野", "侯嘉怡", "田心语", "潘雅楠", "陆晓月", "孙予晴"), "梅思航"),
    ("龙华店", ("朱文轩", "曾映川", "肖晨露", "傅康平", "曹牧之"),
     ("董雨墨", "周子萱", "冯知意", "宋安琪", "俞清扬", "胡之南", "王希宁"), "郭景澄"),
    ("龙岗店", ("梁亦晨", "邹致远", "莫云帆", "何星朗", "林向阳"),
     ("谢予安", "严欣然", "张佳穗", "李曼青", "吴颂扬", "徐敏仪", "刘雨歆"), "汪文静"),
    ("坪山店", ("曾思睿", "黄仲夏", "张知行", "陶星宇", "邓安然"),
     ("陈文竹", "苏南乔", "贺新月", "刘若楠", "蓝晓琳", "卢嘉文", "韦之恒"), "冉佳慧"),
    ("大鹏店", ("蔡泽林", "庄沐晨", "潘哲宇", "崔曼妮", "唐思雨"),
     ("高朗月", "何予心", "韩语彤", "伍沛文", "金晨曦", "康悦然", "严子瑜"), "段清泉"),
)
SKILLS = {
    SENIOR: "咖啡出品,设备调校,点单结算,带教",
    PART_TIME: "基础饮品,点单结算,取餐交付",
    MANAGER: "门店巡检,人员调度,交接盘点",
}


def register(db, name, store, position, hourly_rate):
    existing = db.execute("SELECT id FROM staff WHERE name=? AND store=?",
                          (name, store)).fetchone()
    details = (store, position, SKILLS[position], int(position == SENIOR), hourly_rate * 100)
    if existing:
        db.execute("UPDATE staff SET store=?, position=?, skills=?, certified=?, hourly_cents=? WHERE id=?",
                   (*details, existing["id"]))
        return existing["id"]
    return db.execute("INSERT INTO staff (store,position,skills,certified,hourly_cents,name) VALUES (?,?,?,?,?,?)",
                      (*details, name)).lastrowid


def add_shift(db, store, day, block, role, employee, rest=(None, None)):
    db.execute("""INSERT INTO shifts (store,day,start,end,role,staff_id,break_start,break_end)
                  VALUES (?,?,?,?,?,?,?,?)""", (store, day, *block, role, employee, *rest))


def available(db, employee, day):
    db.execute("INSERT OR IGNORE INTO roster_availability VALUES (?,?,?,?)", (employee, day, 390, 1350))


def install_roster(db, stores):
    """Install new branches in pairs; the two managers split weekend duty."""
    managers = []
    for store_index, (store, senior_names, part_names, manager) in enumerate(stores):
        seniors = [register(db, name, store, SENIOR, 40 + i) for i, name in enumerate(senior_names)]
        partners = [register(db, name, store, PART_TIME, 28 + i % 3) for i, name in enumerate(part_names)]
        manager_id = register(db, manager, store, MANAGER, 48)
        managers.append(manager_id)
        for employee in [*seniors, *partners, manager_id]:
            db.execute("DELETE FROM roster_availability WHERE staff_id=?", (employee,))
        for day in range(7):
            for index, (block, rest) in enumerate(zip(SERVICE_BLOCKS, BREAKS)):
                employee = seniors[(day + index) % len(seniors)]
                add_shift(db, store, day, block, SENIOR, employee, rest)
                available(db, employee, day)
            # Alternate Monday standby coverage between the stores in each pair.
            if day or store_index % 2 == 0:
                available(db, seniors[(day + 3) % len(seniors)], day)
            for index, (_, start, end) in enumerate(PEAKS):
                for seat in range(2):
                    employee = partners[(day + index * 2 + seat) % len(partners)]
                    add_shift(db, store, day, (start, end), PART_TIME, employee)
                    available(db, employee, day)
    for day in range(7):
        for index, (store, *_) in enumerate(stores):
            pair_start = index - index % 2
            manager = managers[index] if day < 5 else managers[pair_start + day - 5]
            visit = MANAGER_VISITS[day % 3 if day < 5 else index % 2]
            add_shift(db, store, day, visit, MANAGER, manager)
            available(db, manager, day)
