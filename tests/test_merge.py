import unittest
from revision_reconcile.merge import reconcile, apply_patch
class MergeTests(unittest.TestCase):
    def test_disjoint_fields_merge(self):
        merged, conflicts=reconcile({'a':1,'b':1},{'a':2,'b':1},{'a':1,'b':2})
        self.assertEqual((merged,conflicts),({'a':2,'b':2},[]))
    def test_same_value_converges(self):
        merged, conflicts=reconcile({'a':1},{'a':2},{'a':2})
        self.assertEqual((merged,conflicts),({'a':2},[]))
    def test_conflict_preserves_head_until_choice(self):
        merged, conflicts=reconcile({'a':1,'b':1},{'a':2,'b':1},{'a':3,'b':2})
        self.assertEqual(merged,{'a':2,'b':2})
        self.assertEqual(conflicts,['a'])
    def test_delete_and_null_are_distinct(self):
        merged, conflicts=reconcile({'a':1},{'a':None},{})
        self.assertEqual(merged,{'a':None})
        self.assertEqual(conflicts,['a'])
    def test_boolean_number_differ(self):
        merged, conflicts=reconcile({'x':0},{'x':True},{'x':1})
        self.assertEqual((merged,conflicts),({'x':True},['x']))
    def test_patch_removes_and_adds(self):
        self.assertEqual(apply_patch({'a':1,'b':2},{'a':None},['b']),{'a':None})
    def test_patch_overlap_invalid(self):
        with self.assertRaises(ValueError): apply_patch({'a':1},{'a':2},['a'])
