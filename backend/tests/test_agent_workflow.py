from app.agents.workflow import agent


def test_access_request_requires_approval():
    result = agent.invoke({
        "user_input": "I need access permission to the company portal"
    })

    assert result["category"] == "access_request"
    assert result["requires_approval"] is True


def test_laptop_issue_does_not_require_approval():
    result = agent.invoke({
        "user_input": "My laptop is not working properly"
    })

    assert result["category"] == "hardware_software"
    assert result["requires_approval"] is False