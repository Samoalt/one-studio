import unittest
from independent_assurance.qualification_fixes import artifact_content, representation_keys, technical_coherence
from independent_assurance.benchmark import evaluate

def pages(text, page=1):
    return [(page, (text, 0))]

class LiveQualificationFixes(unittest.TestCase):
    def test_personnel_body_without_heading_repetition(self):
        m = {"key":"form-3", "title":"PER-2 \x00\x00\x00Personnel details"}
        self.assertTrue(artifact_content(m,pages("PER-2 Personnel details\nProposed position: Architect\nName: A. Example\nAcademic qualification: BArch",11)))
        self.assertFalse(artifact_content(m,pages("PER-2 Personnel details\nWorking draft - not for submission")))
    def test_methodology_body(self):
        m = {"key":"technical-methodology","title":"Construction methodology"}
        self.assertTrue(artifact_content(m,pages("Scope: Excavate oversite to 150mm depth over 400 m2 and foundation trenches not exceeding 1.5m deep. Method: All excavation will be carried out using manual labour and hand tools. Inspection and testing follow.",17)))
        self.assertFalse(artifact_content(m,pages("Construction methodology\nWorking draft - not for submission")))
    def test_programme_body(self):
        m = {"key":"technical-programme","title":"Work programme"}
        self.assertTrue(artifact_content(m,pages("Programme: 18 working days\nWork package\nStart\nFinish\nDays\nWP001 day 1 day 10 10",23)))
        self.assertFalse(artifact_content(m,pages("Work programme\nWorking draft")))
    def test_companion_and_duplicate(self):
        def art(k, key):
            return {"key":representation_keys({"key":k},[key])[0],"rendered":True,"placeholder":False,"physical_pages":[1]}
        case={"id":"x","required":["programme"],"forbidden":[],"fields":{},"withheld":[],"dependencies":[],"source_pages":{},"expected_execution":"withheld"}
        obs={"schema":"studio.benchmark-observation.v1","case_id":"x","execution":"withheld","draft_available":True,
             "artifacts":[art("technical-programme","programme"),art("technical-gantt","programme")]}
        self.assertTrue(evaluate(case,obs)["passed"])
        obs["artifacts"].append(art("another-primary","programme"))
        self.assertFalse(evaluate(case,obs)["passed"])
        self.assertEqual(representation_keys({"key":"boq-grand-summary"},["boq"]),["boq_summary"])
    def test_coherence_not_presence(self):
        result=technical_coherence({"technical-methodology":pages("Activities will be overlapped to fit within the stated 8-day duration.",17),
                                    "technical-programme":pages("Start Finish Days 8",23)})
        self.assertEqual(result["state"],"review_required")
        self.assertFalse(result["qualified"])
        self.assertEqual(result["findings"][0]["code"],"narrative_duration_compression")
        self.assertEqual(technical_coherence({})["state"],"not_run")
        self.assertFalse(technical_coherence({"technical-methodology":pages("Method: works."),
                                              "technical-programme":pages("Start Finish Days 8")})["qualified"])
