"""Operating week for the two fictional demo stores. Times are minutes after midnight."""

from ..studio.catalog import MENU, SPECIALISTS, SPECIAL_ROLE

STORES = (
    ("禾岸咖啡", "河套店", ("林可", "陈晓", "陆遥", "许晴", "韩青", "叶舟", "顾宁", "丁夏", "苏棠"), "唐悦"),
    ("栖桥咖啡", "口岸店", ("周宁", "赵禾", "罗川", "陶然", "方桐", "宋雨", "温遥", "杨帆", "邓晨"), "沈岚"),
)
OPEN_HOURS = (420, 1230)
STAFF_HOURS = (390, 1260)
CORE_BLOCKS = ((390, 840), (810, 1260))
PART_TIME_BLOCKS = ((420, 660), (660, 840), (840, 1050), (1050, 1230))
PEAK_BLOCKS = ((480, 660), (720, 840))
PEAK_DAYS = tuple(range(7))
MANAGER_VISITS = ((540, 720), (840, 1020), (1080, 1260))
SENIOR_BARISTA = "持证资深咖啡师"
PART_TIME = "兼职"
EMPLOYEE_CATEGORIES = (SENIOR_BARISTA, PART_TIME)
MAX_WEEKLY_MINUTES = 40 * 60
PART_TIME_WEEKLY_MINUTES = 24 * 60
PART_TIME_DAILY_AVERAGE_MINUTES = 4 * 60
OVERTIME_WEEKLY_MINUTES = 32 * 60
OVERTIME_MULTIPLIER = 1.5
SKILLS = {
    SENIOR_BARISTA: "饮品制作,设备清洁",
    PART_TIME: "点单结算,取餐交付,备料,贴标打包",
    "店长": "店长,收银,门店巡检,交接盘点",
}

def register(db, name, store, old_store, position, hourly_cents):
    existing = db.execute("SELECT id FROM staff WHERE name=? AND store IN (?,?)",
                          (name, old_store, store)).fetchone()
    if existing:
        db.execute("UPDATE staff SET store=?, position=?, skills=?, hourly_cents=COALESCE(hourly_cents,?) WHERE id=?",
                   (store, position, SKILLS[position], hourly_cents, existing["id"]))
        return existing["id"]
    return db.execute("INSERT INTO staff (name,store,position,skills,hourly_cents) VALUES (?,?,?,?,?)",
                      (name, store, position, SKILLS[position], hourly_cents)).lastrowid


def install_roster(db):
    db.execute("UPDATE shifts SET archived=1")
    for store, old_store, names, manager_name in STORES:
        positions = [SENIOR_BARISTA] * 3 + [PART_TIME] * 6
        wages = (4000, 4000, 4000, 2500, 2500, 2800, 2800, 2800, 2800)
        for name, position, rate in zip(names, positions, wages):
            register(db, name, store, old_store, position, rate)
        register(db, manager_name, store, old_store, "店长", 4500)
    populate_week(db, None)


def populate_week(db, week_start):
    staff = {(person["store"], person["name"]): person["id"] for person in db.execute("SELECT id,store,name FROM staff")}
    managers = [staff[store, manager] for store, _, _, manager in STORES]
    for store_index, (store, _, names, _) in enumerate(STORES):
        team = [staff[store, name] for name in names]
        senior_team, part_timers = team[:3], team[3:]
        hours = dict.fromkeys(part_timers, 0)
        for day in range(7):
            for offset, block in enumerate(CORE_BLOCKS):
                senior = senior_team[(day * 2 + store_index + offset) % len(senior_team)]
                add_shift(db, store, day, block, SENIOR_BARISTA, senior, week_start=week_start)
            if week_start is None:
                for employee in senior_team:
                    available(db, employee, day, STAFF_HOURS)
                for employee in part_timers:
                    available(db, employee, day, OPEN_HOURS)

            assignments = list(PART_TIME_BLOCKS)
            if day in PEAK_DAYS:
                assignments.extend(PEAK_BLOCKS)
            remaining = part_timers.copy()
            for block in sorted(assignments, key=lambda window: window[0] - window[1]):
                employee = min(remaining, key=hours.get)
                remaining.remove(employee)
                hours[employee] += block[1] - block[0]
                add_shift(db, store, day, block, PART_TIME, employee, week_start=week_start)
        if max(hours.values()) > PART_TIME_WEEKLY_MINUTES:
            raise ValueError("样例兼职班表超出周工时上限。")

    if week_start is not None:
        specialist_week(db, week_start)

    for day in range(7):
        for index, (store, _, _, _) in enumerate(STORES):
            manager = managers[index]
            visit = MANAGER_VISITS[day % 3]
            if day >= 5:
                # Saturday and Sunday alternate the duty manager between both stores.
                manager = managers[day - 5]
                visit = MANAGER_VISITS[index]
            add_shift(db, store, day, visit, "店长", manager, week_start=week_start)
            if week_start is None:
                available(db, manager, day, STAFF_HOURS)


def add_shift(db, store, day, block, role, employee, *, week_start=None, created_by_request=None):
    db.execute("""INSERT INTO shifts (store,day,start,end,role,staff_id,week_start,created_by_request)
        VALUES (?,?,?,?,?,?,?,?)""", (store, day, *block, role, employee, week_start, created_by_request))


def available(db, employee, day, block):
    db.execute("INSERT OR IGNORE INTO roster_availability VALUES (?,?,?,?)",
               (employee, day, *block))

def install_specialists(db):
    skills = ",".join([SPECIAL_ROLE] + [coffee.name for coffee in MENU if coffee.minutes])
    for store, name, days, _, _ in SPECIALISTS:
        db.execute("INSERT OR IGNORE INTO studio_store(store) VALUES(?)", (store,))
        row = db.execute("SELECT staff_id FROM studio_staff WHERE store=?", (store,)).fetchone()
        if row:
            continue
        employee = db.execute("INSERT INTO staff(name,store,position,skills) VALUES(?,?,?,?)",
                              (name, store, SPECIAL_ROLE, skills)).lastrowid
        db.execute("INSERT INTO studio_staff VALUES(?,?)", (store, employee))
        for day in days:
            available(db, employee, day, (480, 1200))
    db.execute("INSERT OR IGNORE INTO studio_preferences(staff_id) SELECT id FROM staff")


def specialist_week(db, week_start):
    for store, _, days, start, end in SPECIALISTS:
        employee = db.execute("SELECT staff_id FROM studio_staff WHERE store=?", (store,)).fetchone()[0]
        for day in days:
            add_shift(db, store, day, (start, end), SPECIAL_ROLE, employee, week_start=week_start)
