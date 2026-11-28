"""Reservation-only production for the two coffee counters in the simulated week."""

import secrets

from .catalog import BY_CODE, MENU, REMOTE_ROLE, SPECIAL_ROLE, SPECIALISTS
from .relay import clock_text
from .rules import evaluate, reward_cents, uncovered
from ..database import rows, transaction

STORES = tuple(spec[0] for spec in SPECIALISTS)
OPEN = ("待核单", "已核单")
FAST = "快取菜单"
NORMAL = "完整菜单"


def number(data, key, low, high):
    value = data.get(key)
    if type(value) is not int or not low <= value <= high:
        raise ValueError("时间、星期或员工编号无效。")
    return value


def location(data):
    name = data.get("store")
    if name not in STORES:
        raise ValueError("请选择有效门店。")
    return name


def clock(db):
    return dict(db.execute("SELECT day,minute FROM studio_clock WHERE id=1").fetchone())


def stamp(day, minute):
    return day * 1440 + minute


def duty(db, store, day):
    return rows(
        db,
        """SELECT s.*,p.name,p.skills,k.staff_id IS NOT NULL AS certified FROM shifts s
        JOIN staff p ON p.id=s.staff_id LEFT JOIN studio_staff k ON k.staff_id=p.id
        WHERE s.store=? AND s.day=? AND s.archived=0 AND NOT EXISTS
        (SELECT 1 FROM requests r WHERE r.shift_id=s.id AND r.version=s.version
          AND r.status NOT IN ('已调整','已撤销')) ORDER BY s.start,s.id""",
        (store, day),
    )


def floor_ready(duties, a, b):
    return all(
        not uncovered(a, b, [(s["start"], s["end"]) for s in duties if s["role"] == role])
        for role in ("咖啡师", "收银")
    )


def machine(db, store):
    return dict(db.execute("SELECT * FROM studio_store WHERE store=?", (store,)).fetchone())


def craft_coverage(product, a, b, duties, equipment):
    for left, right, mode in equipment.get("service_windows", ()):
        if left < b and right > a and mode != NORMAL:
            return None, mode
    if product.method == "espresso" and not equipment["machine_ok"]:
        return None, "意式机停机"
    if not floor_ready(duties, a, b):
        return None, "现场咖啡师或收银缺岗"
    chef = next(
        (
            s
            for s in duties
            if s["role"] == SPECIAL_ROLE
            and s["certified"]
            and product.name in s["skills"].split(",")
            and s["start"] <= a
            and b <= s["end"]
        ),
        None,
    )
    return (chef, "") if chef else (None, "缺少能全程制作的专席咖啡师")


def history(db, bid, detail):
    db.execute("INSERT INTO studio_history(booking_id,detail) VALUES(?,?)", (bid, detail))

def lookup(db, ticket):
    if not isinstance(ticket, str) or not (
        row := db.execute("SELECT * FROM studio_bookings WHERE ticket=?", (ticket,)).fetchone()
    ):
        raise ValueError("未找到这张预约单。")
    return dict(row)

def remote_team(db, store, now):
    a = now["minute"]
    if a + 15 > 1440:
        return []
    target = dict(store=store, day=now["day"], start=a, end=a + 15, role=REMOTE_ROLE, staff_id=None)
    quiet = a < 480 or a >= 1320
    return [p for p in evaluate(db, target) if p["full"] and (not quiet or p["night_ok"])]


class Counter:
    """Reservation and production state machine shared by both roster calendars."""
    duty = staticmethod(duty)
    remote_team = staticmethod(remote_team)
    opening = (480, 1320)

    def select_day(self, db, data):
        return number(data, "day", 0, 6)

    def day_label(self, day):
        return "周" + "一二三四五六日"[day]

    def equipment(self, db, store, day):
        return machine(db, store)

    def menu_day(self, selected, now):
        return now["day"]

    def queue(self, db, store, data):
        return rows(db, "SELECT * FROM studio_bookings WHERE store=? ORDER BY day,start,id", (store,))

    def record_remote(self, db, store, now, person):
        return db.execute("""INSERT INTO shifts(store,day,role,start,end,staff_id)
                             VALUES(?,?,?,?,?,?)""", (store, now["day"], REMOTE_ROLE,
                             now["minute"], now["minute"] + 15, person["id"])).lastrowid

    def review(self, db, day=None):
        from .agent import review_pending
        review_pending(db, range(7) if day is None else {day})

    def slots(self, db, store, day, product, now, exclude=0):
        duties = self.duty(db, store, day)
        equip = self.equipment(db, store, day)
        busy = rows(
            db,
            """SELECT start,end FROM studio_bookings WHERE store=? AND day=? AND id<>?
            AND status<>'已取消'""",
            (store, day, exclude),
        )
        result = []
        for a in range(self.opening[0], self.opening[1] + 1 - product.minutes, 15):
            b = a + product.minutes
            if stamp(day, a) <= stamp(now["day"], now["minute"]) or any(
                r["start"] < b and r["end"] > a for r in busy
            ):
                continue
            chef, _ = craft_coverage(product, a, b, duties, equip)
            if chef:
                result.append({"start": a, "end": b, "chef": chef["name"], "staff_id": chef["staff_id"]})
        return result


    def menu(self, db, store, day, moving=None):
        now = clock(db)
        view_day = self.menu_day(day, now)
        equip = self.equipment(db, store, view_day)
        duties = self.duty(db, store, view_day)
        planned = next((mode for left, right, mode in equip.get("service_windows", ())
                        if left <= now["minute"] < right), NORMAL)
        if planned != NORMAL:
            mode = planned
        elif not floor_ready(duties, now["minute"], now["minute"] + 1):
            mode = "现场暂停接单"
        elif not equip["machine_ok"] and not equip["quick"]:
            mode = "快取待店长批准"
        else:
            mode = FAST if equip["quick"] else NORMAL
        products = []
        for coffee in MENU:
            entry = coffee.public()
            if coffee.minutes:
                same = (
                    moving
                    and moving["status"] in OPEN
                    and moving["store"] == store
                    and moving["coffee"] == coffee.code
                )
                entry["slots"] = self.slots(db, store, day, coffee, now, moving["id"] if same else 0)
                entry["status"] = "可预约" if entry["slots"] else "当日暂无可约时段"
            else:
                ready = mode == NORMAL or (mode == FAST and coffee.method == "batch")
                entry["status"] = "现场供应" if ready else "暂停供应"
            products.append(entry)
        return {
            "products": products,
            "store": store,
            "day": day,
            "clock": now,
            "mode": mode,
            "stores": STORES,
            "resident": next(s[1] for s in SPECIALISTS if s[0] == store),
            "machine_ok": bool(equip["machine_ok"]),
        }


    def booking_info(self, db, booking):
        b = booking
        product = BY_CODE[b["coffee"]]
        assigned, reason = craft_coverage(
            product, b["start"], b["end"], self.duty(db, b["store"], b["day"]), self.equipment(db, b["store"], b["day"])
        )
        now = clock(db)
        if b["status"] in OPEN and stamp(now["day"], now["minute"]) > stamp(b["day"], b["start"]):
            reason = "已过制作开始时间"
        actual = db.execute("SELECT name FROM staff WHERE id=?", (b["maker"],)).fetchone()
        issue = reason if b["status"] in OPEN else ""
        if (
            b["status"] == "制作中"
            and product.method == "espresso"
            and not machine(db, b["store"])["machine_ok"]
        ):
            issue = "意式机停机，待设备恢复后出品"
        return {
            **{k: v for k, v in b.items() if k != "nonce"},
            "name": product.name,
            "chef": actual[0] if actual else (assigned["name"] if assigned else ""),
            "issue": issue,
            "history": [
                r["detail"]
                for r in rows(
                    db, "SELECT detail FROM studio_history WHERE booking_id=? ORDER BY id", (b["id"],)
                )
            ],
        }


    def selected_slot(self, db, store, day, coffee, start, exclude=0):
        match = next(
            (slot for slot in self.slots(db, store, day, coffee, clock(db), exclude) if slot["start"] == start), None
        )
        if not match:
            raise ValueError("此时段已满、已过或无法制作，请刷新后另选。")
        return match


    def reserve(self, db, data):
        store = location(data)
        code = data.get("coffee")
        coffee = BY_CODE.get(code)
        if not coffee or not coffee.minutes:
            raise ValueError("此预约台只接受两款专席限定。")
        day, start = self.select_day(db, data), number(data, "start", 0, 1439)
        nonce = data.get("nonce")
        if not isinstance(nonce, str) or not 8 <= len(nonce) <= 100:
            raise ValueError("请从菜单重新提交。")
        old = db.execute("SELECT * FROM studio_bookings WHERE nonce=?", (nonce,)).fetchone()
        if old:
            if (old["store"], old["coffee"], old["day"], old["start"]) != (store, code, day, start):
                raise ValueError("此预约提交编号已使用，请重新选择。")
            return dict(old)
        slot = self.selected_slot(db, store, day, coffee, start)
        ticket = secrets.token_hex(6).upper()
        bid = db.execute(
            """INSERT INTO studio_bookings(ticket,nonce,store,coffee,price,day,start,end,status)
            VALUES(?,?,?,?,?,?,?,?,'待核单')""",
            (ticket, nonce, store, code, coffee.price, day, start, slot["end"]),
        ).lastrowid
        history(
            db,
            bid,
            f'已预留{slot["chef"]}的专席，{clock_text(start)}–{clock_text(slot["end"])}，¥{coffee.price}。',
        )
        return lookup(db, ticket)


    def process(self, db, data):
        action = data.get("action")
        b = lookup(db, data.get("ticket"))
        status = b["status"]
        if action == "lookup":
            return b
        now = clock(db)
        current = stamp(now["day"], now["minute"])
        at = stamp(b["day"], b["start"])
        store = b["store"]
        coffee = BY_CODE[b["coffee"]]
        if action == "cancel":
            if status == "已取消":
                return b
            if status not in OPEN:
                raise ValueError("已进入制作的预约不能取消。")
            db.execute("UPDATE studio_bookings SET status='已取消' WHERE id=?", (b["id"],))
            detail = "预约已取消，专席时段已释放。"
        elif action == "move":
            if status not in OPEN:
                raise ValueError("只有尚未开工的预约可以改约。")
            day, start = self.select_day(db, data), number(data, "start", 0, 1439)
            slot = self.selected_slot(db, store, day, coffee, start, b["id"])
            db.execute(
                "UPDATE studio_bookings SET day=?,start=?,end=? WHERE id=?", (day, start, slot["end"], b["id"])
            )
            detail = f'已改约{self.day_label(day)} {clock_text(start)}，专席 {slot["chef"]}。'
        elif action in ("check", "remote"):
            if status == "已核单":
                return b
            if status != "待核单" or current > at:
                raise ValueError("此单已过时或不在待核单队列。")
            if self.booking_info(db, b)["issue"]:
                raise ValueError("制作条件已变化，请先改约或恢复排班。")
            if action == "remote":
                pid = number(data, "staff_id", 1, 2**31 - 1)
                person = next((p for p in self.remote_team(db, store, now) if p["id"] == pid), None)
                if not person:
                    raise ValueError("该员工当前无法跨店远程核单。")
                remote_id = self.record_remote(db, store, now, person)
                db.execute("INSERT INTO studio_contacts(staff_id) VALUES(?)", (pid,))
                self.review(db, now["day"])
                detail = f'{person["store"]}的{person["name"]}同意远程核单，计入 15 分钟工时和 5 元支援奖励。'
            else:
                clerk = next(
                    (
                        s
                        for s in self.duty(db, store, now["day"])
                        if s["role"] == "收银" and s["start"] <= now["minute"] < s["end"]
                    ),
                    None,
                )
                if not clerk:
                    raise ValueError("此时本店没有在岗收银，请选择跨店支援或调整演示时间。")
                pid, remote_id = clerk["staff_id"], None
                detail = clerk["name"] + "完成本店核单。"
            db.execute(
                "UPDATE studio_bookings SET status='已核单',checked_by=?,remote_shift=?,support_cents=? WHERE id=?",
                (pid, remote_id, reward_cents(0, 15) if remote_id else 0, b["id"]),
            )
        elif action in ("start", "finish"):
            pid = number(data, "staff_id", 1, 2**31 - 1)
            if action == "start":
                if status == "制作中" and b["maker"] == pid:
                    return b
                chef, reason = craft_coverage(
                    coffee, b["start"], b["end"], self.duty(db, store, b["day"]), self.equipment(db, store, b["day"])
                )
                if status != "已核单" or current != at or not chef or chef["staff_id"] != pid:
                    raise ValueError(reason or "须在预约起点，由覆盖全程的专席咖啡师凭已核单预约开工。")
                if db.execute(
                    "SELECT 1 FROM studio_bookings WHERE status='制作中' AND (store=? OR maker=?)", (store, pid)
                ).fetchone():
                    raise ValueError("上一份预约仍在制作，请先登记出品。")
                db.execute("UPDATE studio_bookings SET status='制作中',maker=? WHERE id=?", (pid, b["id"]))
                detail = chef["name"] + "凭预约开始制作。"
            else:
                if status == "已出品" and b["maker"] == pid:
                    return b
                if status != "制作中" or b["maker"] != pid or current < stamp(b["day"], b["end"]):
                    raise ValueError("须由开工的咖啡师在制作时段结束后登记出品。")
                if coffee.method == "espresso" and not machine(db, store)["machine_ok"]:
                    raise ValueError("意式机停机，请先恢复设备再登记出品。")
                db.execute("UPDATE studio_bookings SET status='已出品' WHERE id=?", (b["id"],))
                detail = "制作完成，已凭预约出品。"
        else:
            raise ValueError("未知预约操作。")
        history(db, b["id"], detail)
        return lookup(db, b["ticket"])


    def counter(self, path, data):
        action = data.get("action")
        with transaction(path) as db:
            if action in ("menu", "desk"):
                store = location(data)
                if action == "menu":
                    moving = lookup(db, data["ticket"]) if data.get("ticket") else None
                    return self.menu(db, store, self.select_day(db, data), moving)
                now = clock(db)
                details = [
                    self.booking_info(db, b)
                    for b in self.queue(db, store, data)
                ]
                settings = rows(
                    db,
                    """SELECT p.id,p.name,p.store,f.rest,f.cross_ok,f.night_ok,
                    (SELECT count(*) FROM studio_contacts c WHERE c.staff_id=p.id AND c.created>=datetime('now','-28 days')) AS contacts
                    FROM staff p JOIN studio_preferences f ON f.staff_id=p.id ORDER BY p.store,p.id""",
                )
                local_clerk = any(
                    s["role"] == "收银" and s["start"] <= now["minute"] < s["end"]
                    for s in self.duty(db, store, now["day"])
                )
                return {
                    "bookings": details,
                    "clock": now,
                    "equipment": machine(db, store),
                    "preferences": settings,
                    "local_clerk": local_clerk,
                    "chefs": rows(
                        db,
                        "SELECT p.id,p.name FROM staff p JOIN studio_staff k ON k.staff_id=p.id ORDER BY p.id",
                    ),
                    "remote_team": [
                        {"id": p["id"], "name": p["name"], "store": p["store"]}
                        for p in self.remote_team(db, store, now)
                    ],
                }
            if action == "preferences":
                pid, rest = number(data, "staff_id", 1, 2**31 - 1), number(data, "rest", -1, 6)
                if not all(type(data.get(k)) is bool for k in ("cross_ok", "night_ok")):
                    raise ValueError("接班意愿无效。")
                if not db.execute(
                    "UPDATE studio_preferences SET rest=?,cross_ok=?,night_ok=? WHERE staff_id=?",
                    (rest, data["cross_ok"], data["night_ok"], pid),
                ).rowcount:
                    raise ValueError("员工不存在。")
            elif action == "clock":
                db.execute(
                    "UPDATE studio_clock SET day=?,minute=? WHERE id=1",
                    (self.select_day(db, data), number(data, "minute", 0, 1439)),
                )
            elif action in ("fault", "restore", "quick", "full"):
                store = location(data)
                if action == "full" and not machine(db, store)["machine_ok"]:
                    raise ValueError("请先确认意式机恢复。")
                if action in ("fault", "restore"):
                    db.execute(
                        "UPDATE studio_store SET machine_ok=? WHERE store=?", (action == "restore", store)
                    )
                else:
                    db.execute("UPDATE studio_store SET quick=? WHERE store=?", (action == "quick", store))
                return {"message": "设备或菜单状态已更新。"}
            else:
                b = self.reserve(db, data) if action == "book" else self.process(db, data)
                return {"booking": self.booking_info(db, b)}
            self.review(db)
            return {"message": "设置已保存，待处理邀请已复核。"}


counter = Counter().counter
