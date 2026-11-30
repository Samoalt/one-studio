import unittest
from independent_assurance.discovery import discover

def field(domain,attribute,**kw):
    return dict(id="f",company_id=1,domain=domain,attribute=attribute,**kw)

def fact(id,domain,attribute,value,**kw):
    return dict(id=id,company_id=kw.pop("company_id",1),domain=domain,attribute=attribute,value=value,
                state="verified",source=dict(document_id=9,page=2,quote=str(value)),**kw)

class DiscoveryTests(unittest.TestCase):
    def test_person_isolation_and_alias(self):
        f=field("person","academic qualification",entity_id=10)
        fs=[fact("a","person","person.qualification","Diploma",entity_id=10),
            fact("b","person","qualification","BSc",entity_id=11),
            fact("c","person","qualification","PhD",entity_id=10,company_id=2)]
        r=discover([f],fs)["rows"][0]
        self.assertEqual(r["status"],"available_not_used")
        self.assertEqual(r["proposal"]["fact_ids"],["a"])
        self.assertEqual({x["reason"] for x in r["excluded"]},{"wrong_or_missing_entity","wrong_or_missing_company"})
    def test_conflict_is_not_resolved_by_first_value(self):
        f=field("company","legal_name")
        fs=[fact("a","company","legal_name","A Ltd"),fact("b","company","company.legal_name","B Ltd")]
        r=discover([f],fs)["rows"][0]
        self.assertEqual(r["status"],"conflicting_candidates")
        self.assertIsNone(r["proposal"])
    def test_financial_scope_and_revenue_not_turnover(self):
        scope=dict(year=2024,currency="KES",scale=1,statement_basis="standalone")
        f=field("financial","construction_turnover",**scope)
        fs=[fact("a","financial","revenue",100,**scope),
            fact("b","financial","construction_turnover",200,**dict(scope,year=2023)),
            fact("c","financial","construction_turnover",300,**dict(scope,currency="USD")),
            fact("d","financial","construction_turnover",400,**dict(scope,scale=1000)),
            fact("e","financial","construction_turnover",500,**dict(scope,statement_basis="consolidated"))]
        r=discover([f],fs)["rows"][0]
        self.assertEqual(r["status"],"candidates_excluded")
        self.assertIsNone(r["proposal"])
        self.assertEqual(len(r["excluded"]),4)
    def test_value_mismatch_even_with_valid_provenance(self):
        f=field("equipment","quantity",entity_id=7,unit="unit")
        fs=[fact("a","equipment","quantity",2,entity_id=7,unit="unit")]
        r=discover([f],fs,{"f":{"value":9,"fact_ids":["a"],"state":"populated"}})
        self.assertEqual(r["counts"],{"answer_value_mismatch":1})
    def test_zero_and_numeric_equivalence(self):
        f=field("financial","current_liabilities",year=2024,currency="KES",scale=1,statement_basis="standalone")
        fs=[fact("a","financial","current_liabilities","0.00",year=2024,currency="KES",scale=1,statement_basis="standalone")]
        r=discover([f],fs,{"f":{"value":0,"fact_ids":["a"],"state":"approved"}})
        self.assertEqual(r["utilisation"],1)
    def test_missing_entity_and_unknown_alias(self):
        self.assertEqual(discover([field("person","qualification")],[])["counts"],{"scope_unresolved":1})
        self.assertEqual(discover([field("financial","unknown")],[])["counts"],{"unsupported_attribute":1})
    def test_project_currency(self):
        f=field("project","contract_amount",entity_id=3,currency="KES")
        fs=[fact("a","project","contract_amount",100,entity_id=3,currency="USD")]
        self.assertEqual(discover([f],fs)["counts"],{"candidates_excluded":1})
    def test_untraceable_fact(self):
        f=field("company","legal_name")
        a=fact("a","company","legal_name","X Ltd"); a["source"]={"document_id":1}
        self.assertEqual(discover([f],[a])["counts"],{"candidates_excluded":1})
    def test_duplicate_ids_rejected(self):
        f=field("company","legal_name")
        with self.assertRaises(ValueError): discover([f,f],[])
