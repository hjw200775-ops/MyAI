"""Pixel room geometry and local presentation. Coordinates always describe feet."""
from __future__ import annotations

from collections import deque
import heapq
import json
import math
from pathlib import Path

from PIL import Image

from .assets import BASE_DIR

ROOM_ASSETS = BASE_DIR / "assets" / "pixel_room"
GRID = 4
DIRECTIONS = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}
ACTIONS = {"read", "rest", "work", "water", "hug", "drink", "look", "light"}


class Scene:
    def __init__(self, root: Path = ROOM_ASSETS):
        self.root = root
        self.images = {}
        scene = json.loads((root / "scene.json").read_text(encoding="utf-8"))
        manifest = json.loads((root / "asset_manifest.json").read_text(encoding="utf-8"))
        self.size = (scene["width"], scene["height"])
        self.background = scene["background"]
        self.character = scene["character"]
        spec = manifest["character"]
        self.anchor = spec["anchorPx"]
        self.sizes = {self.background: self.size}
        if (list(self.size) != manifest["room"]["size"] or
                spec["frameSize"] != [self.character["width"], self.character["height"]] or
                self.anchor != [round(d * a) for d, a in zip(spec["frameSize"], self.character["anchor"])]):
            raise ValueError("场景尺寸或角色脚底锚点与清单不符")
        for direction in DIRECTIONS:
            frames = self.character["frames"][direction]
            if len(frames) != 4 or frames != spec["frames"][direction]:
                raise ValueError(f"行走帧不完整：{direction}")
            self.sizes.update(dict.fromkeys(frames, spec["frameSize"]))
        for pose, src in self.character["poses"].items():
            self.sizes[src] = self.character["poseSizes"][pose]
            if self.sizes[src] != spec["poseSizes"][pose]:
                raise ValueError(f"姿势尺寸不符：{pose}")
        self.items = {item["id"]: item for item in scene["items"]}
        self.obstacles = []
        for item in scene["items"]:
            for field in ("src", "alternateSrc"):
                if field in item:
                    self.sizes[item[field]] = (item["width"], item["height"])
            if "collision" in item:
                self.obstacles.append(item["collision"])
            ancestors = {item["id"]}
            parent = item.get("parentId")
            while parent:
                if parent in ancestors or parent not in self.items:
                    raise ValueError(f"父子物件配置无效：{item['id']}")
                ancestors.add(parent)
                parent = self.items[parent].get("parentId")
            if item.get("interactive", True):
                if item["action"] not in ACTIONS or len(item["approach"]) != 2:
                    raise ValueError(f"交互配置无效：{item['id']}")
            for hidden in item.get("actionHiddenIds", []):
                if hidden not in self.items:
                    raise ValueError(f"找不到需要临时隐藏的物品：{hidden}")
        for src in self.sizes:
            if not (root / src).is_file():
                raise FileNotFoundError(f"缺少图片 {src}")
        self.bounds = scene["walkable"]
        self.spawn = (scene["spawn"]["x"], scene["spawn"]["y"])
        self.nodes = {(x, y) for x in range(0, self.size[0], GRID)
                      for y in range(0, self.size[1], GRID) if self.passable(x, y)}

    def image(self, src):
        if src not in self.images:
            with Image.open(self.root / src) as image:
                if image.size != tuple(self.sizes[src]):
                    raise ValueError(f"图片尺寸不符：{src}")
                self.images[src] = image.convert("RGBA")
        return self.images[src]

    def passable(self, x, y):
        r = self.character["collisionRadius"]
        left, top, width, height = self.bounds
        if not (left + r <= x <= left + width - r and top + r <= y <= top + height - r):
            return False
        return not any(l - r < x < l + w + r and t - r < y < t + h + r
                       for l, t, w, h in self.obstacles)

    def clear_step(self, a, b):
        # Swept feet, including a newly interrupted fractional starting position.
        x, y = a
        dx, dy = b[0] - x, b[1] - y
        steps = max(1, math.ceil(math.hypot(dx, dy)))
        return all(self.passable(x + dx*i/steps, y + dy*i/steps) for i in range(1, steps+1))

    def route(self, origin, target):
        if not self.passable(*target):
            return None
        def nearest(point):
            x, y = (round(v / GRID) * GRID for v in point)
            nearby = [(x + dx, y + dy) for dx in (-GRID, 0, GRID) for dy in (-GRID, 0, GRID)]
            return min((p for p in nearby if p in self.nodes and self.clear_step(point, p)),
                       key=lambda p: math.dist(p, point), default=None)
        start, end = nearest(origin), nearest(target)
        if start is None or end is None:
            return None
        frontier = [(0, 0, start)]
        previous = {start: None}
        costs = {start: 0}
        while frontier:
            _, cost, point = heapq.heappop(frontier)
            if point == end:
                path = deque([target])
                while point is not None:
                    path.appendleft(point)
                    point = previous[point]
                return path
            if cost != costs[point]:
                continue
            x, y = point
            for dx, dy in DIRECTIONS.values():
                nxt = (x + dx*GRID, y + dy*GRID)
                new_cost = cost + GRID
                if nxt in self.nodes and new_cost < costs.get(nxt, math.inf):
                    costs[nxt] = new_cost
                    previous[nxt] = point
                    heuristic = abs(nxt[0] - end[0]) + abs(nxt[1] - end[1])
                    heapq.heappush(frontier, (new_cost + heuristic, new_cost, nxt))
        return None


class RoomMotion:
    def __init__(self, scene):
        self.scene = scene
        self.feet = scene.spawn
        self.facing = "down"
        self.lit = False
        self.cancel()

    def cancel(self):
        self.path = deque()
        self.pending = self.active = self.direction = None
        self.remaining = None
        self.desired_light = None
        self.clock = 0
        self.walking = False
        self.message = "待机"

    def navigate(self, target, item=None):
        self.cancel()
        route = self.scene.route(self.feet, target)
        if route is None:
            self.message = "这里走不过去，请点选空地。"
            return
        self.path = route
        self.pending = item
        self.message = "正在走向" + item["name"] if item else "散步中"

    def interact(self, item):
        self.navigate(tuple(item["approach"]), item)

    def advance(self, dt, follow=False):
        budget = dt * self.scene.character["speed"]
        self.walking = False
        if self.direction:
            self.facing = self.direction
            dx, dy = DIRECTIONS[self.direction]
            dest = self.feet[0] + dx*budget, self.feet[1] + dy*budget
            if self.scene.clear_step(self.feet, dest):
                self.feet = dest
                self.walking = True
        while self.path and budget > 0:
            x, y = self.feet
            dest = self.path[0]
            dx, dy = dest[0] - x, dest[1] - y
            distance = math.hypot(dx, dy)
            if distance:
                self.facing = ("right" if dx > 0 else "left") if abs(dx) > abs(dy) else ("down" if dy > 0 else "up")
                self.walking = True
            if distance > budget:
                self.feet = x + dx*budget/distance, y + dy*budget/distance
                break
            self.feet = self.path.popleft()
            budget -= distance
        self.clock = self.clock + dt if self.walking else 0
        if not self.path and self.pending:
            self.active, self.pending = self.pending, None
            self.walking = False
            action = self.active["action"]
            self.facing = "up" if action == "look" else "down"
            self.remaining = None if follow else 4
            self.message = self.active.get("dialogue", self.active["name"])
            if action == "light":
                self.lit = not self.lit if self.desired_light is None else self.desired_light
                self.message = "灯亮了" if self.lit else "灯熄了"
        elif self.remaining is not None:
            self.remaining -= dt
            if self.remaining <= 0:
                self.cancel()
        elif not self.path and self.message == "散步中" and not self.direction:
            self.message = "待机"

    def visible(self, item):
        hidden = self.active.get("actionHiddenIds", ()) if self.active else ()
        # The closed book has its own pickup pose but no explicit hide list in v0.1.
        if self.active and self.active["id"] == "book_closed":
            hidden = (*hidden, "book_closed")
        while item:
            if item["id"] in hidden:
                return False
            item = self.scene.items.get(item.get("parentId"))
        return True

    def item_source(self, item):
        return item.get("alternateSrc", item["src"]) if self.lit else item["src"]

    def sprites(self):
        """Back to front tuples (depth, id, source, x, y, width, height)."""
        layers = []
        for item in self.scene.items.values():
            if self.visible(item):
                depth = item.get("sortY", item["y"] + item["height"]) if item["layer"] == "object" else -1000 + item["order"]
                layers.append((depth, item["id"], self.item_source(item), item["x"], item["y"], item["width"], item["height"]))
        char = self.scene.character
        action = self.active["action"] if self.active else None
        pose = char["poses"].get(action)
        frame = (1, 2, 3, 2)[int(self.clock * 7) % 4] if self.walking else 0
        src = pose or char["frames"][self.facing][frame]
        w, h = self.scene.sizes[src]
        x = self.feet[0] - self.scene.anchor[0] * w / char["width"]
        y = self.feet[1] - self.scene.anchor[1] * h / char["height"]
        pos = self.active.get("posePlacement", {}) if pose else {}
        layers.append((pos.get("sortY", self.feet[1]), "player", src,
                       pos.get("x", x), pos.get("y", y), pos.get("width", w), pos.get("height", h)))
        return sorted(layers, key=lambda row: row[0])

    def hit(self, x, y):
        for _, key, src, left, top, w, h in reversed(self.sprites()):
            item = self.scene.items.get(key)
            if item and item.get("interactive", True) and left <= x < left+w and top <= y < top+h:
                if self.scene.image(src).getpixel((int(x-left), int(y-top)))[3]:
                    return item
        return None
