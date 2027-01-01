"""Check anonymous Super Bot lesson metrics without using private conversations."""
import unittest

from handbook_export import review


class LessonReport(unittest.TestCase):
    def setUp(self):
        self.row={"variant":"a","participants":4,"completed":3,"questions":2}
        self.report={"format":"mango-lesson-1","trial":"b"*24,"groups":[self.row]}

    def test_summary(self):
        result=review(self.report)
        self.assertFalse(result["both_present"])
        self.assertEqual(result["groups"]["a"]["completion"],0.75)
        self.assertEqual(result["groups"]["a"]["questions_per_user"],0.5)
        self.report["groups"].append(dict(self.row,variant="b",completed=0))
        result=review(self.report)
        self.assertTrue(result["both_present"])
        self.assertEqual(result["groups"]["b"]["completion"],0)

    def test_invalid_or_personal_fields(self):
        for edits in ({"participants":0},{"variant":"c"},{"completed":5},{"completed":False},
                      {"questions":-1},{"questions":401},{"telegram_id":12},{"text":"private"}):
            with self.assertRaises(ValueError):
                review(dict(self.report,groups=[dict(self.row,**edits)]))
        for bad in (dict(self.report,owner_id=123),dict(self.report,groups=[self.row,self.row]),
                    dict(self.report,format="unknown"),dict(self.report,trial=None)):
            with self.assertRaises(ValueError):
                review(bad)

    def test_legacy_input(self):
        row={"consent":True,"variant":"b","complete":False,"clarify":1}
        self.assertEqual(review({"trial":[row,{"consent":False}]})["b"]["questions"],1)
        for invalid in ({"trial":"a"*24}, None, {"trial":[None]}, {"trial":[dict(row,telegram_id=1)]},
                        {"trial":[dict(row,consent=False)]},{"trial":[dict(row,clarify=101)]}):
            with self.assertRaises(ValueError):
                review(invalid)

    def test_empty_is_not_a_zero_completion(self):
        self.assertEqual(review(dict(self.report,groups=[]))["groups"],{})


if __name__=="__main__":
    unittest.main()
