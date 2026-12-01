import datetime
import json
import unittest
import unittest.mock

import pytest
from asgiref.sync import async_to_sync

from nabd.tests.mock import MockWriter, NabdMockTestCase
from nabd.tests.utils import close_old_async_connections
from nabweatherd import models, rfid_data
from nabweatherd.nabweatherd import NabWeatherd


class FakeMeteoFranceClient:
    """Météo-France client with fixed data. The tests used to call the live
    API and failed whenever it answered with a weather class pynab does not
    know (the rabbit then stays silent, so one packet is missing)."""

    daily_forecast = [
        {"weather12H": {"desc": "Pluie"}, "T": {"max": 9}},
        {"weather12H": {"desc": "Ensoleillé"}, "T": {"max": 17}},
    ]
    rain_forecast = [{"rain": 1}, {"rain": 2}, {"rain": 1}]
    position = {"rain_product_available": 1}
    rain_requests = 0

    def get_forecast_for_place(self, place):
        forecast = unittest.mock.Mock()
        forecast.daily_forecast = self.daily_forecast
        forecast.position = self.position
        return forecast

    def get_rain(self, latitude, longitude):
        FakeMeteoFranceClient.rain_requests += 1
        rain = unittest.mock.Mock()
        rain.forecast = self.rain_forecast
        return rain


def get_nabweatherd_instance(**kwargs):
    object = NabWeatherd()
    object.get_system_tz = lambda: "Europe/Paris"
    return object


class TestNabWeatherd(unittest.TestCase):
    def test_aliases(self):
        service = get_nabweatherd_instance()
        weather_class = service.normalize_weather_class("Pluie forte")
        self.assertEqual(weather_class, "Pluie forte")
        weather_class = service.normalize_weather_class("None")
        self.assertEqual(weather_class, None)

    def test_hail_storm_spellings(self):
        # Météo-France sends both the singular and the plural (PR #492)
        service = get_nabweatherd_instance()
        for desc in ("Orage avec grêle", "Orages avec grêle"):
            self.assertEqual(service.normalize_weather_class(desc), desc)

    def test_english_classes(self):
        # Météo-France sometimes answers in English (issue #1): each English
        # text gets the class of its French counterpart.
        service = get_nabweatherd_instance()
        pairs = {
            "Overcast sky": "Couvert",
            "Slight showers": "Averses faibles",
            "Cloudy": "Eclaircies",
            "Partly Cloudy": "Peu nuageux",
            "Fog patches": "Bancs de Brouillard",
            "Slight snow": "Neige faible",
            "Storms": "Orages",
        }
        for english, french in pairs.items():
            self.assertEqual(service.normalize_weather_class(english), english)
            self.assertEqual(
                NabWeatherd.WEATHER_CLASSES[english][0],
                NabWeatherd.WEATHER_CLASSES[french][0],
            )

    def test_icon_classes(self):
        # Unknown descriptions fall back on the picture code (upstream #371)
        service = get_nabweatherd_instance()
        cases = {
            "p1j": "sunny",
            "p2n": "sunny",
            "p2bisn": "cloudy",
            "p3bisj": "cloudy",
            "p4n": "cloudy",
            "p7bisj": "foggy",
            "p13terj": "rainy",
            "p15n": "rainy",
            "p16j": "stormy",
            "p22tern": "snowy",
            "p24bisj": "rainy",
            "p28n": "stormy",
        }
        for icon, sky in cases.items():
            weather_class = service.normalize_weather_class("Nouveau", icon)
            self.assertEqual(
                NabWeatherd.WEATHER_CLASSES[weather_class][0], sky, icon
            )
        for icon in (None, "", "p31j", "p0j", "x14j", "p14jx"):
            self.assertIsNone(service.normalize_weather_class("Nouveau", icon))
        # A known description wins: p2bis is "Variable", cloudy
        self.assertEqual(
            service.normalize_weather_class("Variable", "p2bisj"), "Variable"
        )

    def test_forecast_without_weather(self):
        service = get_nabweatherd_instance()
        self.assertIsNone(service.forecast_weather_class({"weather12H": None}))
        self.assertIsNone(service.forecast_weather_class({}))
        self.assertEqual(
            service.forecast_weather_class(
                {"weather12H": {"desc": None, "icon": "p14j"}}
            ),
            "Pluie",
        )

    UNKNOWN_CLASS_DATA = {
        "weather_animation_type": "weather_only",
        "current_weather_class": None,
        "next_rain": False,
        "today_forecast_weather_class": None,
        "today_forecast_max_temp": 12,
        "tomorrow_forecast_weather_class": None,
        "tomorrow_forecast_max_temp": 14,
    }

    def test_unknown_class_has_no_animation(self):
        # An unknown description (e.g. in English, issue #371) used to raise
        # KeyError: None. The weather animation is skipped instead.
        service = get_nabweatherd_instance()
        service.writer = MockWriter()
        for animation_type in ("weather_only", "weather_and_rain"):
            info_data = dict(
                self.UNKNOWN_CLASS_DATA, weather_animation_type=animation_type
            )
            self.assertIsNone(service.get_animation(info_data))

    def test_tomorrow_max_temp(self):
        # Tomorrow's maximum temperature used to be read from today's forecast
        class FakeClient:
            def get_forecast_for_place(self, place):
                forecast = unittest.mock.Mock()
                forecast.daily_forecast = [
                    {"weather12H": {"desc": "Pluie"}, "T": {"max": 9}},
                    {"weather12H": {"desc": "Ensoleillé"}, "T": {"max": 17}},
                ]
                return forecast

            def get_rain(self, latitude, longitude):
                raise RuntimeError("no rain data")

        service = get_nabweatherd_instance()
        config_t = (
            TestNabWeatherdDB.RENNES_LOCATION,
            NabWeatherd.UNIT_CELSIUS,
            "weather_only",
            3,
            None,
            False,
        )
        with unittest.mock.patch(
            "nabweatherd.nabweatherd.MeteoFranceClient", FakeClient
        ), unittest.mock.patch("nabweatherd.nabweatherd.Place"):
            data = async_to_sync(service.fetch_info_data)(config_t)
        self.assertEqual(data["today_forecast_max_temp"], 9)
        self.assertEqual(data["tomorrow_forecast_max_temp"], 17)
        self.assertEqual(data["tomorrow_forecast_weather_class"], "Ensoleillé")

    def test_no_rain_product(self):
        # Météo-France only forecasts the next hour's rain in mainland
        # France: elsewhere the rain request failed with 400 Bad Request
        # (upstream #442). It is no longer sent.
        class FakeOverseasClient(FakeMeteoFranceClient):
            position = {"name": "Le Tampon"}

        service = get_nabweatherd_instance()
        config_t = (
            TestNabWeatherdDB.RENNES_LOCATION,
            NabWeatherd.UNIT_CELSIUS,
            "weather_and_rain",
            3,
            None,
            False,
        )
        FakeMeteoFranceClient.rain_requests = 0
        with unittest.mock.patch(
            "nabweatherd.nabweatherd.MeteoFranceClient", FakeOverseasClient
        ), unittest.mock.patch("nabweatherd.nabweatherd.Place"):
            data = async_to_sync(service.fetch_info_data)(config_t)
        self.assertEqual(FakeMeteoFranceClient.rain_requests, 0)
        self.assertFalse(data["next_rain"])
        self.assertEqual(data["today_forecast_weather_class"], "Pluie")

    def test_unknown_class_says_nothing(self):
        service = get_nabweatherd_instance()
        writer = MockWriter()
        service.writer = writer
        config_t = (
            TestNabWeatherdDB.RENNES_LOCATION,
            NabWeatherd.UNIT_CELSIUS,
            "weather_only",
            3,
            None,
            False,
        )
        expiration = datetime.datetime(2019, 4, 22, 0, 0, 0)
        for forecast in ("today", "tomorrow"):
            async_to_sync(service.perform_additional)(
                expiration, forecast, self.UNKNOWN_CLASS_DATA, config_t
            )
        self.assertEqual(writer.written, [])


@pytest.mark.django_db(transaction=True)
class TestNabWeatherdDB(unittest.TestCase):
    RENNES_LOCATION = dict(
        insee="35238",
        name="Rennes",
        lat=48.11417,
        lon=-1.68083,
        country="FR",
        admin="Bretagne",
        admin2="35",
        postCode="35000",
    )

    def setUp(self):
        patcher = unittest.mock.patch(
            "nabweatherd.nabweatherd.MeteoFranceClient",
            FakeMeteoFranceClient,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        close_old_async_connections()

    def test_fetch_info_data(self):
        service = get_nabweatherd_instance()

        data = async_to_sync(service.fetch_info_data)(
            (
                TestNabWeatherdDB.RENNES_LOCATION,
                NabWeatherd.UNIT_CELSIUS,
                "weather_and_rain",
                3,
                None,
                False,
            )
        )
        self.assertTrue("current_weather_class" in data)
        self.assertTrue("today_forecast_weather_class" in data)
        self.assertTrue("today_forecast_max_temp" in data)
        self.assertTrue("tomorrow_forecast_weather_class" in data)
        self.assertTrue("tomorrow_forecast_max_temp" in data)
        self.assertTrue("next_rain" in data)
        self.assertTrue("weather_animation_type" in data)
        self.assertEqual(data["today_forecast_weather_class"], "Pluie")
        self.assertEqual(data["today_forecast_max_temp"], 9)
        self.assertEqual(data["tomorrow_forecast_weather_class"], "Ensoleillé")
        self.assertEqual(data["tomorrow_forecast_max_temp"], 17)
        self.assertTrue(data["next_rain"])

    def test_perform_both(self):
        service = get_nabweatherd_instance()
        writer = MockWriter()
        service.writer = writer
        config_t = (
            TestNabWeatherdDB.RENNES_LOCATION,
            NabWeatherd.UNIT_CELSIUS,
            "weather_and_rain",
            3,
            None,
            False,
        )
        expiration = datetime.datetime(2019, 4, 22, 0, 0, 0)
        async_to_sync(service.perform)(expiration, "today", config_t)
        self.assertEqual(len(writer.written), 3)
        packet = writer.written[0]
        packet_json = json.loads(packet.decode("utf8"))
        self.assertEqual(packet_json["type"], "info")
        self.assertEqual(packet_json["info_id"], "nabweatherd_rain")
        packet = writer.written[1]
        packet_json = json.loads(packet.decode("utf8"))
        self.assertEqual(packet_json["type"], "info")
        self.assertEqual(packet_json["info_id"], "nabweatherd")
        self.assertTrue("animation" in packet_json)
        packet = writer.written[2]
        packet_json = json.loads(packet.decode("utf8"))
        self.assertEqual(packet_json["type"], "message")
        self.assertTrue("signature" in packet_json)
        self.assertTrue("body" in packet_json)

    def test_perform_rain(self):
        service = get_nabweatherd_instance()
        writer = MockWriter()
        service.writer = writer
        config_t = (
            TestNabWeatherdDB.RENNES_LOCATION,
            NabWeatherd.UNIT_CELSIUS,
            "rain_only",
            3,
            None,
            False,
        )
        expiration = datetime.datetime(2019, 4, 22, 0, 0, 0)
        async_to_sync(service.perform)(expiration, "today", config_t)
        self.assertEqual(len(writer.written), 3)
        packet = writer.written[0]
        packet_json = json.loads(packet.decode("utf8"))
        self.assertEqual(packet_json["type"], "info")
        self.assertEqual(packet_json["info_id"], "nabweatherd_rain")
        packet = writer.written[1]
        packet_json = json.loads(packet.decode("utf8"))
        self.assertEqual(packet_json["type"], "info")
        self.assertEqual(packet_json["info_id"], "nabweatherd")
        self.assertFalse("animation" in packet_json)
        packet = writer.written[2]
        packet_json = json.loads(packet.decode("utf8"))
        self.assertEqual(packet_json["type"], "message")
        self.assertTrue("signature" in packet_json)
        self.assertTrue("body" in packet_json)

    def test_perform(self):
        service = get_nabweatherd_instance()
        writer = MockWriter()
        service.writer = writer
        config_t = (
            TestNabWeatherdDB.RENNES_LOCATION,
            NabWeatherd.UNIT_CELSIUS,
            "weather_only",
            3,
            None,
            False,
        )
        expiration = datetime.datetime(2019, 4, 22, 0, 0, 0)
        async_to_sync(service.perform)(expiration, "today", config_t)
        self.assertEqual(len(writer.written), 3)
        packet = writer.written[0]
        packet_json = json.loads(packet.decode("utf8"))
        self.assertEqual(packet_json["type"], "info")
        self.assertEqual(packet_json["info_id"], "nabweatherd_rain")
        packet = writer.written[1]
        packet_json = json.loads(packet.decode("utf8"))
        self.assertEqual(packet_json["type"], "info")
        self.assertEqual(packet_json["info_id"], "nabweatherd")
        self.assertTrue("animation" in packet_json)
        packet = writer.written[2]
        packet_json = json.loads(packet.decode("utf8"))
        self.assertEqual(packet_json["type"], "message")
        self.assertTrue("signature" in packet_json)
        self.assertTrue("body" in packet_json)

    def test_asr(self):
        config = models.Config.load()
        config.location = TestNabWeatherdDB.RENNES_LOCATION
        config.unit = NabWeatherd.UNIT_CELSIUS
        config.weather_animation_type = "weather_only"
        config.save()
        service = get_nabweatherd_instance()
        writer = MockWriter()
        service.writer = writer
        packet = {
            "type": "asr_event",
            "nlu": {"intent": "nabweatherd/forecast"},
        }
        async_to_sync(service.process_nabd_packet)(packet)
        self.assertEqual(len(writer.written), 3)
        packet = writer.written[0]
        packet_json = json.loads(packet.decode("utf8"))
        self.assertEqual(packet_json["type"], "info")
        self.assertEqual(packet_json["info_id"], "nabweatherd_rain")
        packet = writer.written[1]
        packet_json = json.loads(packet.decode("utf8"))
        self.assertEqual(packet_json["type"], "info")
        self.assertEqual(packet_json["info_id"], "nabweatherd")
        self.assertTrue("animation" in packet_json)
        packet = writer.written[2]
        packet_json = json.loads(packet.decode("utf8"))
        self.assertEqual(packet_json["type"], "message")
        self.assertTrue("signature" in packet_json)
        self.assertTrue("body" in packet_json)


class TestRFIDData(unittest.TestCase):
    def test_serialize(self):
        self.assertEqual(b"\x01", rfid_data.serialize("today"))
        self.assertEqual(b"\x02", rfid_data.serialize("tomorrow"))
        self.assertEqual(b"\x01", rfid_data.serialize("unknown"))

    def test_unserialize(self):
        self.assertEqual("today", rfid_data.unserialize(b"\x01"))
        self.assertEqual("tomorrow", rfid_data.unserialize(b"\x02"))
        self.assertEqual("today", rfid_data.unserialize(b""))
        self.assertEqual("today", rfid_data.unserialize(b"unknown"))


@pytest.mark.django_db
class TestNabWeatherdRun(NabdMockTestCase):
    def tearDown(self):
        NabdMockTestCase.tearDown(self)
        close_old_async_connections()

    def test_connect(self):
        self.do_test_connect(NabWeatherd)
