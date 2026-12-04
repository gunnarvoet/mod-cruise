import modcruise


def test_package_version_is_the_distribution_version():
    from importlib.metadata import version

    assert modcruise.__version__ == version("modcruise")


def test_public_api():
    from modcruise import (  # noqa: F401
        Bathymetry,
        Cruise,
        Plan,
        check_zones,
        compute_schedule,
        plan_of_day,
    )


def test_ship_mode_public_api():
    for name in ["PositionRecord", "FeedConfig", "ProjectionConfig", "project", "Cursor"]:
        assert hasattr(modcruise, name), name


def test_grid_layers_public_api():
    names = {"publish_grid", "publish_file", "GridError", "GridSidecar", "LayersConfig"}
    assert names <= set(modcruise.__all__)
    for name in names:
        assert hasattr(modcruise, name), name
