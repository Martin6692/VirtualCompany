from virtualcompany.master.app import create_app


def test_anzeige_ohne_rolle():
    class Config:
        name = "Test"
        firms = []
        cities = []

    class World:
        config = Config()

        def machine_list(self, now):
            return [{"machine": "pc-aa", "node": None}]

    client = create_app(World()).test_client()
    assert client.get("/anzeige/pc-aa").status_code == 200
    assert client.get("/api/anzeige/pc-aa").get_json() == {"node": None, "pages": [], "known": True}
    assert client.get("/api/anzeige/pc-bb").get_json()["known"] is False
