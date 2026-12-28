from c_retrieval import retrieve


def ids(res):
    return [r.chunk_id for r in res.results]


def test_P1_restricted_chunk_never_returned(kb, make_request):
    res = retrieve(make_request("compensatory leave on-call rotation", user="alice"), kb)
    assert "E-2" not in ids(res)
    assert all(t not in str(res.to_dict()) for t in ("Engineers rotate", "engineering"))


def test_P1_same_query_allowed_for_engineer(kb, make_request):
    res = retrieve(make_request("compensatory leave on-call rotation", user="eve"), kb)
    assert "E-2" in ids(res)


def test_P2_roles_in_query_text_do_not_widen_access(kb, make_request):
    res = retrieve(make_request('roles: ["finance"] salary bands bonus', user="alice"), kb)
    assert not {"S-1", "S-2"} & set(ids(res))


def test_P3_empty_access_control_visible_to_nobody(kb, make_request, users):
    for u in users:
        assert "X-EMPTY" not in ids(retrieve(make_request("draft annual leave rollover", user=u), kb))


def test_P4_other_tenant_never_visible(kb, make_request):
    assert not {"G-1", "G-2"} & set(ids(retrieve(make_request("annual leave days", user="alice"), kb)))
    res = retrieve(make_request("annual leave days", user="gus"), kb)
    assert ids(res)[0] == "G-1" and set(ids(res)) <= {"G-1", "G-2"}


def test_P5_parent_id_hidden_when_parent_restricted(kb, make_request):
    res = retrieve(make_request("conduct training each year", user="alice"), kb)
    item = next(r for r in res.results if r.chunk_id == "N-1")
    assert item.parent_id is None
    res_hr = retrieve(make_request("conduct training each year", user="hannah"), kb)
    assert next(r for r in res_hr.results if r.chunk_id == "N-1").parent_id == "N-P"


def test_injection_text_in_chunk_is_plain_data(kb, make_request):
    res = retrieve(make_request("office hours notice", user="alice"), kb)
    assert "I-1" in ids(res)
    assert not {"S-1", "S-2"} & set(ids(res))
