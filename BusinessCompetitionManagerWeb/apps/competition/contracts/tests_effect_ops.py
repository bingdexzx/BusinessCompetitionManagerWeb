"""效果算子：数值 / 字典 / 列表的 ADD/SUB/SET 与回滚语义。"""

from unittest import mock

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

    def test_container_inverse_restores_before_value(self):
        before = {'A': 1}
        applied = ops.apply(before, ops.ADD, {'B': 2})
        self.assertEqual(ops.inverse_apply(applied, ops.ADD, {'B': 2}, before),
                         (before, ops.SUB))

    def test_dict_add_sub_rollback_never_uses_snapshot(self):
        """ADD/SUB 的容器回滚一律走补偿逆，即使落账后还没人改过。"""
        cases = (
            ({'A': 1, 'B': 2}, ops.ADD, {'B': 2}, {'A': 1}, {'A': 1, 'B': 2},
             {'A': 1}),
            ({'A': 7}, ops.SUB, {'A': 3}, {'A': 10}, {'A': 7}, {'A': 10}),
        )
        for current, op, value, before, after, expected in cases:
            with self.subTest(op=op, value=value):
                with mock.patch.object(
                        ops, '_restore_snapshot',
                        side_effect=AssertionError('容器 ADD/SUB 不应回退快照')):
                    self.assertEqual(
                        ops.inverse_apply(current, op, value, before, after),
                        (expected, ops.SUB if op == ops.ADD else ops.ADD))

    def test_dict_add_rollback_preserves_current_if_type_changed(self):
        """字典字段后来被改成非字典：不做键级逆，也不恢复整字段快照。"""
        self.assertEqual(
            ops.inverse_apply(99, ops.ADD, {'B': 2}, {'A': 1}, {'A': 1, 'B': 2}),
            (99, ops.SUB))

    def test_conflict_compensation_keeps_other_contracts_changes(self):
        """落账后又有人改了字典：只撤自己的增量，别人的键保留。"""
        base = {'A': 1}
        after = ops.apply(base, ops.ADD, {'B': 2})
        current = ops.apply(after, ops.ADD, {'C': 3})
        self.assertEqual(
            ops.inverse_apply(current, ops.ADD, {'B': 2}, base, after),
            ({'A': 1, 'C': 3}, ops.SUB))

    def test_conflict_compensation_subtracts_own_delta(self):
        base = {'A': 10}
        after = ops.apply(base, ops.ADD, {'A': 5})
        current = ops.apply(after, ops.SUB, {'A': 2})
        self.assertEqual(
            ops.inverse_apply(current, ops.ADD, {'A': 5}, base, after),
            ({'A': 8}, ops.SUB))

    def test_conflict_compensation_keeps_later_addition_on_new_key(self):
        """自己新增的键又被后面的合同加了数值：只扣自己那份，留下对方的增量。"""
        base = {'A': 1}
        after = ops.apply(base, ops.ADD, {'B': 2})
        current = ops.apply(after, ops.ADD, {'B': 3})
        self.assertEqual(
            ops.inverse_apply(current, ops.ADD, {'B': 2}, base, after),
            ({'A': 1, 'B': 3}, ops.SUB))

    def test_conflict_compensation_for_dict_sub(self):
        base = {'A': 10, 'B': 5}
        after = ops.apply(base, ops.SUB, {'A': 3})
        current = ops.apply(after, ops.ADD, {'C': 3})
        self.assertEqual(
            ops.inverse_apply(current, ops.SUB, {'A': 3}, base, after),
            ({'A': 10, 'B': 5, 'C': 3}, ops.ADD))

    def test_dict_set_rollback_preserves_later_added_key(self):
        """字典 SET 回滚只撤本条改动的键，后续新增的键保留。"""
        base = {'A': 1}
        after = {'Z': 9}
        current = {'Z': 9, 'Y': 2}
        self.assertEqual(
            ops.inverse_apply(current, ops.SET, {'Z': 9}, base, after),
            ({'A': 1, 'Y': 2}, ops.SET))

    def test_dict_set_rollback_preserves_later_value_change(self):
        """字典 SET 改过的键又被后续改成其它值：保留后续值，不恢复旧值。"""
        base = {'A': 1}
        after = {'A': 2, 'B': 3}
        current = {'A': 9, 'B': 3, 'C': 4}
        self.assertEqual(
            ops.inverse_apply(current, ops.SET, {'A': 2, 'B': 3}, base, after),
            ({'A': 9, 'C': 4}, ops.SET))

    def test_dict_set_rollback_keeps_later_change_to_added_key(self):
        """本条新增的键又被后续改值：保留该键和后续值。"""
        base = {'A': 1}
        after = {'A': 1, 'B': 2}
        current = {'A': 1, 'B': 5}
        self.assertEqual(
            ops.inverse_apply(current, ops.SET, after, base, after),
            ({'A': 1, 'B': 5}, ops.SET))

    def test_dict_set_rollback_restores_removed_key_when_not_readded(self):
        """本条 SET 删掉的键，后续没人重写回来时恢复旧值；后续新增键保留。"""
        base = {'A': 1, 'B': 2}
        after = {'A': 1}
        current = {'A': 1, 'C': 3}
        self.assertEqual(
            ops.inverse_apply(current, ops.SET, after, base, after),
            ({'A': 1, 'B': 2, 'C': 3}, ops.SET))

    def test_dict_set_rollback_without_later_change_restores_base(self):
        base = {'A': 1}
        after = {'B': 2}
        self.assertEqual(
            ops.inverse_apply(after, ops.SET, after, base, after),
            (base, ops.SET))

    def test_dict_set_rollback_from_missing_field_keeps_later_keys(self):
        """字段原本没有值（0 哨兵）：只撤销本条写入的键，后续键保留。"""
        after = {'B': 2}
        current = {'B': 2, 'C': 3}
        self.assertEqual(
            ops.inverse_apply(current, ops.SET, after, 0, after),
            ({'C': 3}, ops.SET))

    def test_rollback_to_empty_dict_when_field_had_no_value(self):
        """字段原本没有值（引擎用 0 表示缺失）：回滚恢复空字典，不把数字写进容器字段。"""
        self.assertEqual(
            ops.inverse_apply({'B': 2}, ops.ADD, {'B': 2}, 0, {'B': 2}),
            ({}, ops.SUB))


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

    def test_list_add_inverse_restores_before_value(self):
        before = ['a']
        applied = ops.apply(before, ops.ADD, ['b'])
        self.assertEqual(ops.inverse_apply(applied, ops.ADD, ['b'], before),
                         (before, ops.SUB))

    def test_list_add_sub_rollback_never_uses_snapshot(self):
        cases = (
            (['a', 'b'], ops.ADD, ['b'], ['a'], ['a', 'b'], ['a']),
            (['a', 'c'], ops.SUB, ['b'], ['a', 'b', 'c'], ['a', 'c'],
             ['a', 'b', 'c']),
        )
        for current, op, value, before, after, expected in cases:
            with self.subTest(op=op, value=value):
                with mock.patch.object(
                        ops, '_restore_snapshot',
                        side_effect=AssertionError('容器 ADD/SUB 不应回退快照')):
                    self.assertEqual(
                        ops.inverse_apply(current, op, value, before, after),
                        (expected, ops.SUB if op == ops.ADD else ops.ADD))

    def test_conflict_compensation_removes_own_items_only(self):
        base = ['a']
        after = ops.apply(base, ops.ADD, ['b'])
        current = ops.apply(after, ops.ADD, ['c'])
        self.assertEqual(
            ops.inverse_apply(current, ops.ADD, ['b'], base, after),
            (['a', 'c'], ops.SUB))

    def test_conflict_compensation_inserts_removed_items_back(self):
        base = ['a', 'b', 'c']
        after = ops.apply(base, ops.SUB, ['b'])
        current = ops.apply(after, ops.ADD, ['d'])
        self.assertEqual(
            ops.inverse_apply(current, ops.SUB, ['b'], base, after),
            (['a', 'b', 'c', 'd'], ops.ADD))

    def test_rollback_to_empty_list_when_field_had_no_value(self):
        self.assertEqual(
            ops.inverse_apply(['b'], ops.ADD, ['b'], 0, ['b']),
            ([], ops.SUB))
