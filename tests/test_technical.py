import pytest
from app.technical import plan, seed

def context():
    return {"boq":[{"id":"1","qty":100},{"id":"2","qty":60}],"approved_qs":True,
            "resources":[{"id":"plant","capacity":1}],"requirements":[{"id":"r"}]}

def model():
    return {"start_date":"2026-11-30","deadline_workdays":10,"activities":[
        {"id":"a","boq_ids":["1"],"productivity":25,"methodology":"Excavate","assumption_confirmed":True,"requirement_ids":["r"],"allocations":[{"resource_id":"plant","quantity":1}]},
        {"id":"b","boq_ids":["2"],"duration_days":3,"predecessors":["a"],"methodology":"Finish","assumption_confirmed":True,"allocations":[{"resource_id":"plant","quantity":1}]}]}

def test_critical_path_and_weekends():
    result=plan(model(),context())
    assert result["working_days"]==7
    assert result["schedule"][1]["finish"]=="2026-12-08"
    assert all(x["critical"] for x in result["schedule"])
    assert not result["findings"]

def test_cycle():
    m=model()
    m["activities"][0]["predecessors"]=["b"]
    with pytest.raises(ValueError,match="Circular"):
        plan(m,context())

def test_parallel_resource_conflict():
    m=model()
    m["activities"][1]["predecessors"]=[]
    assert "resource_conflict" in {f["code"] for f in plan(m,context())["findings"]}

def test_deadline_and_recalculation():
    m=model()
    m["activities"][0]["productivity"]=10
    result=plan(m,context())
    assert result["working_days"]==13
    assert "deadline" in {f["code"] for f in result["findings"]}

def test_unknown_resource_and_missing_coverage():
    m=model()
    m["activities"].pop()
    m["activities"][0]["allocations"][0]["resource_id"]="unverified"
    codes={f["code"] for f in plan(m,context())["findings"]}
    assert {"resource_unverified","uncovered_boq"}<=codes

def test_seed_is_not_approved():
    result=plan(seed(context()),context())
    assert result["status"]=="review_required"

def test_nonfinite_rejected():
    m=model()
    m["activities"][0]["productivity"]=float("nan")
    with pytest.raises(ValueError):
        plan(m,context())
