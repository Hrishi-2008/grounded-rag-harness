import json

from rag_base.demo import main


def test_offline_demo_publishes_bound_response(capsys):
    main()
    output = capsys.readouterr().out
    heading, body = output.split("\n", 1)
    assert heading == "Outcome: verified"
    response = json.loads(body)
    assert response["status"] == "verified"
    assert response["answer_segments"][0]["text"] == "Paid leave is 20 days per year."
    assert response["sources"][0]["document"] == "DOC001"
    assert response["sources"][0]["start"] == 0
    assert response["sources"][0]["anchors"][0]["block_id"] == "p2-b2"
