from app.orders import place_order


def test_place_order_builds_a_user():
    result = place_order("ada", 1)
    assert result["user"] == "ada"
