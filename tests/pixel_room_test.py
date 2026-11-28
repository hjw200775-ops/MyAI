"""ROOM-P1 focused geometry, asset, interruption and presentation checks."""
import unittest
from ui.room_scene import Scene, RoomMotion, DIRECTIONS
from ui.room_activity import Activity, ActivityControl
from PIL import Image


class RoomTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scene = Scene()

    def setUp(self):
        self.m = RoomMotion(self.scene)

    def arrive(self, follow=False):
        for _ in range(900):
            self.m.advance(.033, follow)
            self.assertTrue(self.scene.passable(*self.m.feet))
            if self.m.active:
                return
        self.fail("Approach unreachable")

    def test_pack_and_all_targets(self):
        files = list((self.scene.root / "assets").rglob("*.png"))
        self.assertEqual(len(files), 44)
        for p in files:
            with Image.open(p) as img:
                img.verify()
        for src in self.scene.sizes:
            self.assertEqual(self.scene.image(src).size, tuple(self.scene.sizes[src]))
        targets = [item for item in self.scene.items.values() if item.get("action")]
        self.assertEqual(len(targets), 14)
        for item in targets:
            with self.subTest(item=item["id"]):
                self.m.interact(item)
                self.arrive()
                self.assertEqual(self.m.feet, tuple(item["approach"]))
                for key in item.get("actionHiddenIds", []):
                    self.assertFalse(self.m.visible(self.scene.items[key]))
                pose = item.get("posePlacement")
                layers = self.m.sprites()
                player = next(row for row in layers if row[1] == "player")
                if pose:
                    self.assertEqual(player[3:5], (pose["x"], pose["y"]))
                if item["action"] in self.scene.character["poses"]:
                    self.assertEqual(player[2], self.scene.character["poses"][item["action"]])
                self.m.advance(5)
                self.assertIsNone(self.m.active)
                self.assertTrue(all(self.m.visible(i) for i in self.scene.items.values()))

    def test_foot_collision_frame_and_depth(self):
        desk = self.scene.items["desk"]
        self.assertIsNone(self.scene.route(self.m.feet, (281, 150)))
        for direction in DIRECTIONS:
            self.m.cancel()
            self.m.direction = direction
            self.m.advance(.2)
            sprite = next(r for r in self.m.sprites() if r[1] == "player")
            self.assertIn(sprite[2], self.scene.character["frames"][direction][1:])
            self.assertEqual(sprite[3:5], (self.m.feet[0]-24, self.m.feet[1]-60))
        for xy, behind in [((261, 125), True), ((261, 184), False)]:
            self.m.feet = xy
            ids = [r[1] for r in self.m.sprites()]
            self.assertEqual(ids.index("player") < ids.index(desk["id"]), behind)
        self.assertIsNone(self.m.hit(180, 178))

    def test_follow_dedup_and_free_cache(self):
        manager = ActivityControl(self.m)
        light = Activity(1, "开灯", "lamp_off", True)
        manager.switch(True)
        manager.receive(light)
        self.arrive(True)
        manager.receive(light)
        self.assertFalse(self.m.path)
        self.assertIsNone(self.m.pending)
        self.assertEqual(self.m.active["id"], "lamp_off")
        self.m.advance(800, follow=True)
        self.assertTrue(self.m.lit)
        self.assertIsNotNone(self.m.active)
        manager.switch(False)
        self.m.interact(self.scene.items["cat_plush"])
        self.arrive()
        manager.receive(Activity(2, "读书", "bookshelf"))
        self.assertEqual(self.m.active["action"], "hug")
        manager.switch(True)
        manager.receive(manager.cached)
        self.arrive(True)
        self.assertEqual(self.m.active["action"], "read")
        manager.receive(Activity(3, "观星"))
        self.assertFalse(self.m.path)
        self.assertIsNone(self.m.active)


if __name__ == "__main__":
    unittest.main()
