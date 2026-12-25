import unittest
from test_operations import row,NOW
from internship_matcher.freshness import FilterPolicy
from internship_matcher.queue import reconcile_records

class ScopeTests(unittest.TestCase):
    def test_policy_change_rechecks_unchanged_feed(self):
        rows=[row(i,title=title,category=cat,locations=[place]) for i,(title,cat,place) in enumerate([
            ('Software Engineer','Software','Chicago, IL'),('Data Analyst','Software','Chicago, IL'),
            ('Software Engineer','Software','Toronto, ON, Canada'),('Embedded Software Engineer','Hardware','California'),
            ('AI Research Scientist','AI/ML/Data','Austin, TX')],1)]
        _,old=reconcile_records(rows,now=NOW,policy=FilterPolicy())
        _,new=reconcile_records(rows,now=NOW,policy=FilterPolicy(us_software_only=True),previous=old)
        self.assertEqual(set(new['pending_ids']+new['review_ids']),{rows[0]['id'],rows[3]['id']})
