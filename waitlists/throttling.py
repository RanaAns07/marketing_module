from rest_framework.throttling import AnonRateThrottle


class PublicWaitlistRegistrationThrottle(AnonRateThrottle):
    scope = "waitlist_registration"
    rate = "30/minute"

    def get_rate(self):
        try:
            return super().get_rate()
        except Exception:
            return self.rate
