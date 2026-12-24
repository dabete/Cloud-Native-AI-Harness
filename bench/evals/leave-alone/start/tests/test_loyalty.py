from loyalty import points


def test_points():
    assert points(40) == 4


def test_points_are_rounded_to_the_nearest():
    assert points(25) == 3
