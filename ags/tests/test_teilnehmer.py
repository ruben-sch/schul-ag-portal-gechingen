from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from ags import services
from ags.models import AG, Anmeldung, SchuelerProfile


class TeilnehmerWartelisteTest(TestCase):
    """Teilnehmer und Warteliste einer AG: eine Definition für Statistik, Leiter-Dashboard und Leiter-Mails."""

    def setUp(self):
        self.ag = AG.objects.create(name="A", kapazitaet=1, klassenstufe_min=1, klassenstufe_max=4,
                                    status=AG.Status.APPROVED, verantwortlicher_email='l@t.de',
                                    verantwortlicher_name='L')
        self.jetzt = timezone.now()

    def _anmelden(self, name, prio, status, minuten=0):
        u = User.objects.create(username=f"{name}@t.de", email=f"{name}@t.de")
        p = SchuelerProfile.objects.create(user=u, name=name, klassenstufe=2)
        a = Anmeldung.objects.create(schueler=p, ag=self.ag, prio=prio, status=status)
        # erstellt_am ist auto_now_add: nachträglich setzen, um die Reihenfolge festzulegen.
        Anmeldung.objects.filter(pk=a.pk).update(erstellt_am=self.jetzt + timedelta(minutes=minuten))
        return a

    def test_warteliste_nur_abgelehnte_nach_prio_dann_anmeldezeit(self):
        R = Anmeldung.Status.REJECTED
        spaet = self._anmelden("spaet", 1, R, minuten=5)
        prio2 = self._anmelden("prio2", 2, R, minuten=0)
        frueh = self._anmelden("frueh", 1, R, minuten=1)
        self._anmelden("offen", 1, Anmeldung.Status.PENDING)
        self._anmelden("drin", 1, Anmeldung.Status.ACCEPTED)
        self.assertEqual(list(self.ag.anmeldungen.warteliste()), [frueh, spaet, prio2])

    def test_teilnehmer_nur_zugelassene_nach_name(self):
        A = Anmeldung.Status.ACCEPTED
        b = self._anmelden("Berta", 3, A)
        a = self._anmelden("Anton", 1, A)
        self._anmelden("Carl", 1, Anmeldung.Status.REJECTED)
        self.assertEqual(list(self.ag.anmeldungen.teilnehmer()), [a, b])

    def test_statistik_zeigt_dieselbe_warteliste_wie_die_leiter_mail(self):
        R = Anmeldung.Status.REJECTED
        spaet = self._anmelden("spaet", 1, R, minuten=5)
        frueh = self._anmelden("frueh", 1, R, minuten=1)
        self._anmelden("offen", 1, Anmeldung.Status.PENDING)
        ag = services.get_portal_stats()['ag_stats'][0]
        self.assertEqual(ag.waiting_list, [frueh, spaet])

    def test_leiter_dashboard_zeigt_erst_warteliste_dann_offene_anmeldungen(self):
        offen = self._anmelden("offen", 1, Anmeldung.Status.PENDING, minuten=0)
        abgelehnt = self._anmelden("abgelehnt", 2, Anmeldung.Status.REJECTED, minuten=1)
        drin = self._anmelden("drin", 1, Anmeldung.Status.ACCEPTED)
        leiter = User.objects.create(username='l@t.de', email='l@t.de')
        ag = services.get_managed_ags_data(leiter)[0]
        self.assertEqual(ag.accepted_list, [drin])
        self.assertEqual(ag.waiting_list, [abgelehnt, offen])
        self.assertEqual(ag.total_count, 3)

    def test_export_zeigt_warteliste_in_nachrueckreihenfolge_ohne_offene(self):
        R = Anmeldung.Status.REJECTED
        self._anmelden("Spaet", 1, R, minuten=5)
        self._anmelden("Frueh", 1, R, minuten=1)
        self._anmelden("Offen", 1, Anmeldung.Status.PENDING)
        admin = User.objects.create(username='admin', is_staff=True)
        self.client.force_login(admin)
        html = self.client.get('/stats/export/').content.decode()
        self.assertNotIn("Offen", html)
        self.assertLess(html.index("Frueh"), html.index("Spaet"))
