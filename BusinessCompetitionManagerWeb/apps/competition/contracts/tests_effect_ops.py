"""效果算子：数值 / 字典 / 列表的 ADD/SUB 与回滚语义。"""

from django.test import SimpleTestCase

from plugins_runtime import ops


class NumericOpsTests(SimpleTestCase):
    def test_add_sub_numeric(self):
        self.assertEqual(ops.apply(10, ops.ADD, 5), 15)
        self.assertEqual(ops.apply(10, ops.SUB, 5), 5)
        self.assertEqual(ops.apply(None, ops.ADD, 5), 5)
        self.assertEqual(ops.apply('x', ops.ADD, 5), 5)

    def test_inverse_apply_numeric(self):
        self.assertEqual(ops.inverse_apply(15, ops.ADD, 5, 10), (10, ops.SUB))
        self.assertEqual(ops.inverse_apply(5, ops.SUB, 5, 10), (10, ops.ADD))
        self.assertEqual(ops.inverse_apply({'a': 1}, ops.SET, {'a': 2}, {'a': 1}),
                         ({'a': 1}, ops.SET))


class DictOpsTests(SimpleTestCase):
    def test_add_sums_same_keys(self):
        before = {'A': 1, 'B': 2}
        after = ops.apply(before, ops.ADD, {'A': 1, 'C': 3})
        self.assertEqual(after, {'A': 2, 'B': 2, 'C': 3})
        self.assertEqual(before, {'A': 1, 'B': 2})

    def test_add_on_empty_or_none(self):
        self.assertEqual(ops.apply(None, ops.ADD, {'A': 1}), {'A': 1})
        self.assertEqual(ops.apply('', ops.ADD, {'A': 1}), {'A': 1})

    def test_sub_subtracts_values_per_key(self):
        after = ops.apply({'A': 10, 'B': 5}, ops.SUB, {'A': 3})
        self.assertEqual(after, {'A': 7, 'B': 5})
        after = ops.apply({'A': 10}, ops.SUB, {'A': 3, 'B': 2})
        self.assertEqual(after, {'A': 7, 'B': -2})

    def test_container_inverse_restores_snapshot(self):
        before = {'A': 1}
        applied = ops.apply(before, ops.ADD, {'B': 2})
        self.assertEqual(ops.inverse_apply(applied, ops.ADD, {'B': 2}, before),
                         (before, ops.SET))

    def test_conflict_compensation_keeps_other_contracts_changes(self):
        """落账后又有人改了字典：只撤自己的增量，别人的键保留。"""
        base = {'A': 1}
        after = ops.apply(base, ops.ADD, {'B': 2})
        current = ops.apply(after, ops.ADD, {'C': 3})
        self.assertEqual(
            ops.inverse_apply(current, ops.ADD, {'B': 2}, base, after),
            ({'A': 1, 'C': 3}, ops.SET))

    def test_conflict_compensation_subtracts_own_delta(self):
        base = {'A': 10}
        after = ops.apply(base, ops.ADD, {'A': 5})
        current = ops.apply(after, ops.SUB, {'A': 2})
        self.assertEqual(
            ops.inverse_apply(current, ops.ADD, {'A': 5}, base, after),
            ({'A': 8}, ops.SET))

    def test_conflict_compensation_keeps_later_addition_on_new_key(self):
        """自己新增的键又被后面的合同加了数值：只扣自己那份，留下对方的增量。"""
        base = {'A': 1}
        after = ops.apply(base, ops.ADD, {'B': 2})
        current = ops.apply(after, ops.ADD, {'B': 3})
        self.assertEqual(
            ops.inverse_apply(current, ops.ADD, {'B': 2}, base, after),
            ({'A': 1, 'B': 3}, ops.SET))

    def test_conflict_compensation_for_dict_sub(self):
        base = {'A': 10, 'B': 5}
        after = ops.apply(base, ops.SUB, {'A': 3})
        current = ops.apply(after, ops.ADD, {'C': 3})
        self.assertEqual(
            ops.inverse_apply(current, ops.SUB, {'A': 3}, base, after),
            ({'A': 10, 'B': 5, 'C': 3}, ops.SET))

    def test_conflict_with_set_falls_back_to_snapshot(self):
        """SET 没有可补偿的增量：仍按快照恢复（会覆盖后续改动，文档已声明）。"""
        base = {'A': 1}
        after = {'Z': 9}
        current = {'Z': 9, 'Y': 2}
        self.assertEqual(
            ops.inverse_apply(current, ops.SET, {'Z': 9}, base, after),
            (base, ops.SET))

    def test_rollback_to_empty_dict_when_field_had_no_value(self):
        """字段原本没有值（引擎用 0 表示缺失）：回滚恢复空字典，不把数字写进容器字段。"""
        self.assertEqual(
            ops.inverse_apply({'B': 2}, ops.ADD, {'B': 2}, 0, {'B': 2}),
            ({}, ops.SET))


class ListOpsTests(SimpleTestCase):
    def test_add_is_union_with_dedupe(self):
        after = ops.apply(['a', 'b'], ops.ADD, ['b', 'c', 'a', 'd'])
        self.assertEqual(after, ['a', 'b', 'c', 'd'])

    def test_add_dedupes_deep_values(self):
        after = ops.apply([{'id': 1}], ops.ADD, [{'id': 1}, {'id': 2}])
        self.assertEqual(after, [{'id': 1}, {'id': 2}])

    def test_sub_removes_given_values(self):
        after = ops.apply(['a', 'b', 'c'], ops.SUB, ['b', 'x'])
        self.assertEqual(after, ['a', 'c'])
        after = ops.apply([{'id': 1}, {'id': 2}], ops.SUB, [{'id': 1}])
        self.assertEqual(after, [{'id': 2}])

    def test_container_inverse_restores_snapshot(self):
        before = ['a']
        applied = ops.apply(before, ops.ADD, ['b'])
        self.assertEqual(ops.inverse_apply(applied, ops.ADD, ['b'], before),
                         (before, ops.SET))

    def test_conflict_compensation_removes_own_items_only(self):
        base = ['a']
        after = ops.apply(base, ops.ADD, ['b'])
        current = ops.apply(after, ops.ADD, ['c'])
        self.assertEqual(
            ops.inverse_apply(current, ops.ADD, ['b'], base, after),
            (['a', 'c'], ops.SET))

    def test_conflict_compensation_inserts_removed_items_back(self):
        base = ['a', 'b', 'c']
        after = ops.apply(base, ops.SUB, ['b'])
        current = ops.apply(after, ops.ADD, ['d'])
        self.assertEqual(
            ops.inverse_apply(current, ops.SUB, ['b'], base, after),
            (['a', 'b', 'c', 'd'], ops.SET))

    def test_rollback_to_empty_list_when_field_had_no_value(self):
        self.assertEqual(
            ops.inverse_apply(['b'], ops.ADD, ['b'], 0, ['b']),
            ([], ops.SET))
