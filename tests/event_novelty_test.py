"""Result novelty preserves real changes, quantities and planned/actual status."""
import unittest
from core.event_novelty import subsumed


class Novelty(unittest.TestCase):
    def test_completion_and_tidy_adjective_are_not_another_discovery(self):
        old='已找到五份文件，已将它们从桌面移动到文件夹'
        self.assertTrue(subsumed(old+'，桌面已清爽',[old]))
        self.assertTrue(subsumed('把五份文件收进文件夹，桌面很整洁',[old]))

    def test_new_object_or_quantity_is_real_new_information(self):
        old='把五份文件收进文件夹'
        self.assertFalse(subsumed('把六份文件收进文件夹',[old]))
        self.assertFalse(subsumed('把散落的纸张收进文件夹',[old]))
        self.assertFalse(subsumed('把五份文件放进抽屉',[old]))

    def test_fulfilling_a_plan_is_not_repeating_its_future_tense(self):
        self.assertFalse(subsumed('把纸张放进收纳盒了',['准备把纸张放进收纳盒']))
        self.assertFalse(subsumed('准备把纸张放进收纳盒',['把纸张放进收纳盒了']))

    def test_new_step_and_changed_order_are_not_hidden(self):
        self.assertFalse(subsumed('在文件夹上贴好标签',['把文件放进文件夹']))
        self.assertFalse(subsumed('把文件夹放回桌面',['把桌面文件放进文件夹']))

    def test_negation_scope_ordinal_and_all_are_not_discarded(self):
        self.assertFalse(subsumed('笔已经收好',['笔还没收好']))
        self.assertFalse(subsumed('笔收好，纸没折平',['笔没收好，纸折平']))
        self.assertFalse(subsumed('三本书放好',['第三本书放好']))
        self.assertFalse(subsumed('书都归位',['一本书归位']))


if __name__=='__main__':unittest.main()
