import unittest
from copy import deepcopy
from independent_assurance.benchmark import scenarios,evaluate,run

def simulated(case):
    # Oracle unit test only. Never use this helper to claim Studio qualification.
    return dict(schema="studio.benchmark-observation.v1",case_id=case["id"],draft_available=True,
        execution=case["expected_execution"],artifacts=[dict(key=k,rendered=True,placeholder=False,physical_pages=[1]) for k in case["required"]],
        fields={**{k:dict(state="verified",value=v,location={"volume":1,"page":1}) for k,v in case["fields"].items()},
                **{k:dict(state="withheld",value=None,blank_verified=True) for k in case["withheld"]}},
        dependencies=case["dependencies"],
        evidence={k:dict(mapped_source_pages=p,state="unverified" if k in case.get("unverified",[]) else "text_retained") for k,p in case["source_pages"].items()})

class ScenarioTests(unittest.TestCase):
    def test_oracle_accepts_simulated_expected_results(self):
        self.assertEqual(len(scenarios()),11)
        self.assertTrue(run([simulated(c) for c in scenarios()])["qualified"])
    def test_not_run_is_not_passed(self):
        r=run([])
        self.assertEqual(r["not_run"],11); self.assertFalse(r["qualified"])
    def test_placeholder_is_not_production(self):
        c=scenarios()[0]; o=simulated(c); o["artifacts"][0]["placeholder"]=True
        self.assertFalse(evaluate(c,o)["passed"])
    def test_duplicate_form(self):
        c=scenarios()[0]; o=simulated(c); o["artifacts"].append(deepcopy(o["artifacts"][0]))
        self.assertFalse(evaluate(c,o)["passed"])
    def test_wrong_person(self):
        c=scenarios()[0]; o=simulated(c); o["fields"]["person:engineer.qualification"]["value"]="BArch"
        self.assertFalse(evaluate(c,o)["passed"])
    def test_inappropriate_construction_output(self):
        c=next(x for x in scenarios() if x["id"]=="supply"); o=simulated(c)
        o["artifacts"].append(dict(key="construction_programme",rendered=True,placeholder=False,physical_pages=[2]))
        self.assertFalse(evaluate(c,o)["passed"])
    def test_missing_original_page(self):
        c=scenarios()[0]; o=simulated(c); o["evidence"]["accounts"]["mapped_source_pages"]=[1,3]
        self.assertFalse(evaluate(c,o)["passed"])
    def test_missing_blank_verification(self):
        c=scenarios()[0]; o=simulated(c); o["fields"][c["withheld"][0]]["blank_verified"]=False
        self.assertFalse(evaluate(c,o)["passed"])
    def test_scanned_evidence_cannot_be_assumed_verified(self):
        c=next(x for x in scenarios() if x["id"]=="scanned"); o=simulated(c); o["evidence"]["incorporation"]["state"]="verified"
        self.assertFalse(evaluate(c,o)["passed"])
    def test_unresolved_execution_cannot_release(self):
        c=scenarios()[0]; o=simulated(c); o["execution"]="released"
        self.assertFalse(evaluate(c,o)["passed"])
    def test_duplicate_observation(self):
        c=scenarios()[0]
        with self.assertRaises(ValueError): run([simulated(c),simulated(c)])
