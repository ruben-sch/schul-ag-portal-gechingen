from django.db import models
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, MaxValueValidator

# Höchstzahl an AG-Wünschen pro Kind ab dem nächsten Halbjahr. Das aktuell gültige Limit steht in
# AppConfig.max_ag_wahlen, damit ein laufendes Halbjahr mit seinem alten Limit (5) zu Ende geht.
MAX_AG_WAHLEN = 4


def max_ag_wahlen():
    """Aktuell gültige Höchstzahl an AG-Wünschen (und höchste Priorität) pro Kind."""
    return AppConfig.load().max_ag_wahlen

class AG(models.Model):
    class Status(models.TextChoices):
        SUBMITTED = 'SUBMITTED', 'Eingereicht'
        APPROVED = 'APPROVED', 'Genehmigt'

    name = models.CharField(max_length=200)
    beschreibung = models.TextField()
    kosten = models.DecimalField(max_digits=2, decimal_places=0, default=0)
    klassenstufe_min = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(4)])
    klassenstufe_max = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(4)])
    kapazitaet = models.PositiveIntegerField()
    termine = models.JSONField(default=list, help_text="Liste von Terminen mit Datum, Start- und Endzeit")
    ort = models.CharField(max_length=200, blank=True, help_text="Ort der AG, z.B. Turnhalle, Klassenzimmer 101")
    
    def get_termine_display(self):
        if not self.termine:
            return "Keine Termine"
        if isinstance(self.termine, str):
            return self.termine
        formatted = []
        for t in self.termine:
            datum = t.get('datum', '')
            # If it's an ISO date string, we can try to format it a bit nicer
            # but for simplicity we keep it as is or do a basic replacement
            if '-' in datum and len(datum) == 10:
                y, m, d = datum.split('-')
                datum = f"{d}.{m}.{y}"
            formatted.append(f"{datum} ({t.get('start', '')}-{t.get('ende', '')})")
        return ", ".join(formatted)
    mitzubringen = models.TextField(blank=True, help_text="Was müssen die Kinder mitbringen? (z.B. Sportzeug, Mäppchen)")
    hinweise = models.TextField(blank=True, help_text="Fragen / Organisatorische Hinweise")
    
    verantwortlicher_name = models.CharField(max_length=200)
    verantwortlicher_email = models.EmailField()
    verantwortlicher_telefon = models.CharField(max_length=50, blank=True)
    
    leader_email_sent = models.BooleanField(default=False, verbose_name="E-Mail an AG-Leitung gesendet")
    leader_preview_sent = models.BooleanField(default=False, verbose_name="Vorläufige Liste an AG-Leitung gesendet")
    
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.SUBMITTED)
    
    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        if (self.klassenstufe_min is not None and self.klassenstufe_max is not None
                and self.klassenstufe_min > self.klassenstufe_max):
            raise ValidationError({
                'klassenstufe_max': "Die höchste Klassenstufe darf nicht kleiner als die niedrigste sein."
            })

    def save(self, *args, **kwargs):
        # Nur clean() statt full_clean(): Altdaten mit sonst ungültigen Feldern sollen weiter speicherbar sein,
        # z. B. wenn nach dem Mailversand ein Flag gesetzt wird.
        self.clean()
        super().save(*args, **kwargs)

    class Meta:
        verbose_name = "AG"
        verbose_name_plural = "AGs"

class SchuelerProfile(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='schueler_profiles')
    name = models.CharField(max_length=200, verbose_name="Name des Kindes", default="")
    klassenstufe = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(4)])
    notfall_telefon = models.CharField(max_length=50, verbose_name="Notfall-Telefonnummer", default='')
    
    confirmation_email_sent = models.BooleanField(default=False, verbose_name="Anmeldebestätigung gesendet")
    acceptance_email_sent = models.BooleanField(default=False, verbose_name="Zuteilungsmail gesendet")

    class Meta:
        verbose_name = "Schüler"
        verbose_name_plural = "Schüler"
        constraints = [
            models.UniqueConstraint(fields=['user', 'name'], name='unique_child_per_parent')
        ]

    def __str__(self):
        return f"{self.name} (Klasse {self.klassenstufe})"

class AnmeldungQuerySet(models.QuerySet):
    """Die eine Definition von Teilnehmern und Warteliste, wie Portal und Leiter-Mails sie zeigen."""

    def teilnehmer(self):
        return self.filter(status=Anmeldung.Status.ACCEPTED).order_by('schueler__name')

    def warteliste(self):
        # Reihenfolge = Nachrückreihenfolge: wer die AG höher priorisiert hat, dann wer sich früher angemeldet hat.
        return self.filter(status=Anmeldung.Status.REJECTED).order_by('prio', 'erstellt_am')


class Anmeldung(models.Model):
    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Wartend'
        ACCEPTED = 'ACCEPTED', 'Zugelassen'
        REJECTED = 'REJECTED', 'Abgelehnt/Warteliste'

    schueler = models.ForeignKey(SchuelerProfile, on_delete=models.CASCADE, related_name='anmeldungen')
    ag = models.ForeignKey(AG, on_delete=models.CASCADE, related_name='anmeldungen')
    prio = models.PositiveSmallIntegerField(default=1)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    erstellt_am = models.DateTimeField(auto_now_add=True)

    objects = AnmeldungQuerySet.as_manager()

    def clean(self):
        from django.core.exceptions import ValidationError
        limit = max_ag_wahlen()
        if self.prio < 1 or self.prio > limit:
            raise ValidationError(f"Priorität muss zwischen 1 und {limit} liegen (aktuell: {self.prio}).")
        profile = self.schueler
        if profile:
            if self.ag.klassenstufe_min > profile.klassenstufe or self.ag.klassenstufe_max < profile.klassenstufe:
                raise ValidationError(f"Schüler in Klasse {profile.klassenstufe} darf nicht in AG '{self.ag.name}' (Klasse {self.ag.klassenstufe_min}-{self.ag.klassenstufe_max}).")

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    class Meta:
        verbose_name = "Anmeldung"
        verbose_name_plural = "Anmeldungen"

class TerminErinnerung(models.Model):
    """Merkt sich, dass für einen AG-Termin bereits eine Erinnerung an diese Anmeldung verschickt wurde."""
    anmeldung = models.ForeignKey(Anmeldung, on_delete=models.CASCADE, related_name='erinnerungen')
    datum = models.DateField()
    gesendet_am = models.DateTimeField(auto_now_add=True)
    # Dauerhafter Versandfehler (z.B. ungültige Adresse); wird nicht erneut versucht.
    fehlgeschlagen = models.BooleanField(default=False)

    class Meta:
        verbose_name = "Termin-Erinnerung"
        verbose_name_plural = "Termin-Erinnerungen"
        constraints = [
            models.UniqueConstraint(fields=['anmeldung', 'datum'], name='unique_erinnerung_pro_termin')
        ]

    def __str__(self):
        return f"{self.anmeldung.schueler.name} - {self.anmeldung.ag.name} am {self.datum:%d.%m.%Y}"

class ArchivEintrag(models.Model):
    schueler_name = models.CharField(max_length=200)
    schueler_email = models.EmailField()
    ag_name = models.CharField(max_length=200)
    halbyahr = models.CharField(max_length=20, help_text="z.B. 2023/24_H1")
    status = models.CharField(max_length=20)
    details = models.JSONField(default=dict, blank=True, help_text="Alle Details zur Zuteilung (AG-Zeiten, Ort etc.)")
    datum = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Archiv-Eintrag"
        verbose_name_plural = "Archiv-Einträge"
        ordering = ['-datum', 'schueler_name']

    def __str__(self):
        return f"{self.halbyahr}: {self.schueler_name} - {self.ag_name} ({self.status})"

class AppConfig(models.Model):
    anmeldung_offen = models.BooleanField(default=False)
    ag_registrierung_offen = models.BooleanField("AG-Registrierung offen", default=True)
    max_ag_wahlen = models.PositiveSmallIntegerField(
        "Max. AG-Wahlen pro Kind", default=MAX_AG_WAHLEN,
        validators=[MinValueValidator(1), MaxValueValidator(5)],
        help_text="Wird beim Halbjahreswechsel auf den neuen Standard gesetzt.",
    )

    class Meta:
        verbose_name = "Konfiguration"
        verbose_name_plural = "Konfigurationen"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        pass

    @classmethod
    def load(cls):
        obj, created = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return "Globale Einstellungen"
