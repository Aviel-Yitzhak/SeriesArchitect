import pytest

from series_architect.recommender import features
from series_architect.web import create_app


@pytest.fixture
def app():
    return create_app({"TESTING": True, "SECRET_KEY": "test-secret"})


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture(autouse=True)
def _clear_feature_caches():
    features.clear_cache()
    yield
    features.clear_cache()
