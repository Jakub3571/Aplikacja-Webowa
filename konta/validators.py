# -*- coding: utf-8 -*-
from django.contrib.auth.password_validation import UserAttributeSimilarityValidator
from django.core.exceptions import ValidationError


class PlPodobienstwoHaslaValidator(UserAttributeSimilarityValidator):
    """Jak wbudowany walidator podobieństwa hasła do danych użytkownika,
    ale z pełnym polskim komunikatem (z cudzysłowami)."""

    def get_error_message(self):
        return 'Hasło jest zbyt podobne do „%(verbose_name)s”.'

    def validate(self, password, user=None):
        # „do nazwa użytkownika” → gramatycznie „do nazwy użytkownika” (dopełniacz)
        try:
            super().validate(password, user)
        except ValidationError as e:
            poprawione = [
                m.replace('„nazwa użytkownika”', '„nazwy użytkownika”')
                 .replace('„adres e-mail”', '„adresu e-mail”')
                 .replace('„imię”', '„imienia”')
                 .replace('„nazwisko”', '„nazwiska”')
                for m in e.messages
            ]
            raise ValidationError(poprawione, code=e.code)