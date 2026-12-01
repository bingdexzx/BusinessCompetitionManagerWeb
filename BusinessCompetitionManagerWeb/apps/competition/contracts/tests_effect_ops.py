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
    def test_add_merges_and_overrides(self):
        before = {'A': 1, 'B': 2}
        after = ops.apply(before, ops.ADD, {'B': 20, 'C': 3})
        self.assertEqual(after, {'A': 1, 'B': 20, 'C': 3})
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
