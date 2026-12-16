import unittest
from unittest import mock

from vagas import site
from vagas.busca import aceita_brasil, modo_trabalho
from vagas.collectors import ats, boards

WWI_RSS = """<?xml version="1.0"?><rss><channel>
<item><title>Perfect Garbage is hiring a Marketing &amp; Communications Manager to work from PT, CT, or ET</title>
<link>https://www.workwithindies.com/careers/a</link><guid>https://www.workwithindies.com/careers/a</guid>
<description>Comms. Tags: [Marketing &amp; Community] [Contract]</description><pubDate>Tue, 15 Dec 2026 00:00:00 GMT</pubDate></item>
<item><title>Foo Games is hiring a Community Manager to work remotely from the United States</title>
<link>https://www.workwithindies.com/careers/b</link><guid>b</guid><description>x</description></item>
<item><title>Bar Studio is hiring an Artist to work in Toronto, ON</title>
<link>https://www.workwithindies.com/careers/c</link><guid>c</guid><description>x</description></item>
<item><title>Baz is hiring a Community Lead to work from anywhere</title>
<link>https://www.workwithindies.com/careers/d</link><guid>d</guid><description>x</description></item>
</channel></rss>"""

TT_RSS = """<?xml version="1.0"?><rss xmlns:tt="https://teamtailor.com/locations"><channel><title>Raw Fury</title>
<item><title>Brand Manager in LatAm</title><link>https://jobs.rawfury.com/jobs/1</link><guid>g1</guid><remoteStatus>fully</remoteStatus>
<tt:locations><tt:location><tt:name>Remote</tt:name><tt:city>Stockholm</tt:city><tt:country>Sweden</tt:country></tt:location>
<tt:location><tt:name>Latin America</tt:name><tt:city>Sao Paulo</tt:city><tt:country>Brazil</tt:country></tt:location></tt:locations></item>
<item><title>Community Lead</title><link>https://jobs.rawfury.com/jobs/2</link><guid>g2</guid><remoteStatus>hybrid</remoteStatus></item>
</channel></rss>"""


def gob_job(i, modalidade, tenants=(), pais_empresa="CL"):
    return {"id": i, "links": {"public_url": f"https://www.getonbrd.com/jobs/{i}"}, "attributes": {
        "title": f"Community Manager {i}", "remote_modality": modalidade, "countries": ["Remote"],
        "company": {"data": {"attributes": {"name": "ACME", "country": pais_empresa}}},
        "location_tenants": {"data": [{"attributes": {"name": t}} for t in tenants]},
        "min_salary": 600, "max_salary": 800, "published_at": 1797277902, "category_name": "Digital Marketing"}}


def passa(item, src):
    return modo_trabalho(item, src) == "remote" and aceita_brasil(item, src)[0]


class WorkWithIndiesTests(unittest.TestCase):
    def test_titulo_local_e_fuso(self):
        with mock.patch("vagas.http.get_text", return_value=WWI_RSS):
            items = boards.workwithindies_rss({"params": {}})
        src = {"default_remote": False}
        a, b, c, d = items
        self.assertEqual((a["company"], a["title"]), ("Perfect Garbage", "Marketing & Communications Manager"))
        self.assertIsNone(a["location_text"])                 # fuso horário não é país
        self.assertTrue(a["description"].startswith("Fuso horário: PT, CT, or ET"))
        self.assertTrue(passa(a, src))
        self.assertFalse(passa(b, src))                       # remota só nos EUA
        self.assertFalse(passa(c, src))                       # presencial em Toronto
        self.assertTrue(passa(d, src))                        # anywhere


class GetOnBoardTests(unittest.TestCase):
    def test_modalidades(self):
        resp = {"data": [gob_job(1, "fully_remote"), gob_job(2, "remote_local"), gob_job(3, "remote_local", ["Brazil"]),
                         gob_job(4, "remote_local", pais_empresa="BR"), gob_job(5, "hybrid")],
                "meta": {"total_pages": 1}}
        with mock.patch("vagas.http.get_json", return_value=resp):
            items = boards.getonboard({"params": {"categorias": ["digital-marketing"]}})
        src = {"default_remote": False, "manter_local": True}
        self.assertEqual([passa(i, src) for i in items], [True, False, True, True, False])
        self.assertEqual(items[1]["location_text"], "Remote (CL)")
        self.assertEqual(items[3]["location_text"], "Remote (Brasil)")
        self.assertEqual(items[0]["comp"]["max"], 800)


class TeamtailorTests(unittest.TestCase):
    def test_remoto_e_locais(self):
        with mock.patch("vagas.http.get_text", return_value=TT_RSS):
            items = ats.teamtailor({"id": "tt", "params": {"quadros": ["rawfury"]}})
        self.assertEqual(items[0]["location_text"], "Latin America, Sao Paulo, Brazil")  # "Remote" da sede some
        self.assertEqual(items[0]["company"], "Raw Fury")
        src = {"default_remote": False}
        self.assertTrue(passa(items[0], src))
        self.assertFalse(passa(items[1], src))  # híbrida


class GreenhouseTests(unittest.TestCase):
    def test_so_remota_se_local_ou_titulo_disser(self):
        resp = {"jobs": [
            {"id": 1, "title": "Community Manager", "location": {"name": "Remote"}, "content": "&lt;p&gt;Hi&lt;/p&gt;", "absolute_url": "u1"},
            {"id": 2, "title": "Influencer Coordinator", "location": {"name": "São Paulo, Brazil"}, "content": "remote-friendly team", "absolute_url": "u2"},
            {"id": 3, "title": "Community Lead", "location": {"name": "United States, Remote"}, "content": "", "absolute_url": "u3"}]}
        with mock.patch("vagas.http.get_json", return_value=resp):
            items = ats.greenhouse({"id": "gh", "params": {"quadros": ["roblox"], "nomes": {"roblox": "Roblox"}}})
        src = {"default_remote": False}
        self.assertEqual([passa(i, src) for i in items], [True, False, False])
        self.assertEqual(items[0]["description"], "Hi")
        self.assertEqual(items[0]["company"], "Roblox")

    def test_um_estudio_fora_do_ar_nao_para_os_outros(self):
        from vagas.http import CollectError

        def falso(url, **kw):
            if "/quebrado/" in url:
                raise CollectError("não encontrado (404)", transient=False)
            return {"jobs": [{"id": 9, "title": "Community Manager", "location": {"name": "Remote"}, "absolute_url": "u"}]}
        with mock.patch("vagas.http.get_json", side_effect=falso):
            items = ats.greenhouse({"id": "gh", "params": {"quadros": ["quebrado", "discord"]}})
        self.assertEqual(len(items), 1)


class GeradorTests(unittest.TestCase):
    CFG = {"dias_guardar": 30, "fontes": [
        {"id": "gob", "name": "Get on Board", "method": "fg", "modo": "feed", "interval_min": 60,
         "default_remote": True, "manter_local": True, "remover_sumidas": True}]}

    def setUp(self):
        self.itens = []
        for p in (mock.patch.object(site.config, "load_json", return_value=self.CFG),
                  mock.patch.object(site, "get_collector", return_value=lambda src: self.itens),
                  mock.patch.object(site.time, "sleep")):
            p.start()
            self.addCleanup(p.stop)

    def item(self, i, loc="Remote"):
        return {"source_item_id": i, "title": f"Vaga {i}", "description": "", "location_text": loc, "company": f"E{i}",
                "author": None, "source_url": f"https://x.test/{i}", "published_at": "2099-01-01T00:00:00Z",
                "tags": [], "raw": {}, "comp": None}

    def test_local_mantido_e_vaga_sumida_sai(self):
        self.itens = [self.item("1"), self.item("2")]
        primeiro = site.gerar({})
        self.assertEqual({v["local"] for v in primeiro["vagas"]}, {"Remote"})  # não vira "Remoto"
        self.itens = [self.item("2")]  # a vaga 1 saiu do ar na fonte
        segundo = site.gerar(primeiro, force=True)
        self.assertEqual([v["titulo"] for v in segundo["vagas"]], ["Vaga 2"])
        self.assertEqual(segundo["fontes"]["gob"]["removidas"], 1)


if __name__ == "__main__":
    unittest.main()
