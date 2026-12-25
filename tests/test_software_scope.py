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

    def test_remote_flag_and_multi_location_worksites(self):
        from internship_matcher.software_scope import us_locations
        self.assertEqual(us_locations(['Remote','United States']),[])
        self.assertEqual(us_locations(['Toronto, ON','Chicago, IL (Hybrid)']),['Chicago, IL (Hybrid)'])
        self.assertEqual(us_locations(['Perth, WA','Sydney, Australia']),[])

    def test_research_internship_with_software_suffix_is_excluded(self):
        from internship_matcher.software_scope import role_route
        self.assertEqual(role_route('AI/ML/Data','AI Foundations Research Intern - Software Engineer',['Austin, TX']),'exclude')
