# -*- coding: utf-8 -*-
from django.contrib.auth.password_validation import UserAttributeSimilarityValidator


class PlPodobienstwoHaslaValidator(UserAttributeSimilarityValidator):
    """Jak wbudowany walidator podobieństwa hasła do danych użytkownika,
    ale z pełnym polskim komunikatem (z cudzysłowami)."""

    def get_error_message(self):
        return 'Hasło jest zbyt podobne do „%(verbose_name)s”.'