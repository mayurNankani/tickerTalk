"""Focused mixins and constants backing FormattingService."""

from .comparison import FormattingComparisonMixin
from .constants import (
    FUNDAMENTAL_TOOLTIPS,
    MARKET_PULSE_DISCLAIMER,
    RULES_DISCLAIMER,
    TECHNICAL_LEVELS_DISCLAIMER,
    TECHNICAL_TOOLTIPS,
    _NON_BREAKING_ABBREVS,
)
from .detail_tabs import FormattingDetailTabsMixin
from .fundamental import FormattingFundamentalMixin
from .market_pulse import FormattingMarketPulseMixin
from .price_chart import FormattingChartMixin
from .recommendations import FormattingRecommendationsMixin
from .technical import FormattingTechnicalMixin
from .text_utils import FormattingTextMixin

__all__ = [
    "FUNDAMENTAL_TOOLTIPS",
    "FormattingChartMixin",
    "FormattingComparisonMixin",
    "FormattingDetailTabsMixin",
    "FormattingFundamentalMixin",
    "FormattingMarketPulseMixin",
    "FormattingRecommendationsMixin",
    "FormattingTechnicalMixin",
    "FormattingTextMixin",
    "MARKET_PULSE_DISCLAIMER",
    "RULES_DISCLAIMER",
    "TECHNICAL_LEVELS_DISCLAIMER",
    "TECHNICAL_TOOLTIPS",
    "_NON_BREAKING_ABBREVS",
]
