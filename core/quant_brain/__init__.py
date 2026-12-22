"""Autonomous zero-external-AI Quantitative Brain for XAUUSD."""
from core.quant_brain.advisor import MarketAdvisor, TradeProposal
from core.quant_brain.feature_engine import QuantFeatureBar, extract_quant_features
from core.quant_brain.online_learner import OnlineAdaptiveLearner
from core.quant_brain.synthesizer import (
    StrategyGenome,
    SynthesizedStrategyResult,
    evaluate_genome_bar,
    synthesize_strategies,
)
from core.quant_brain.unified_strategy import (
    UnifiedConfluenceStrategy,
    UnifiedEvaluation,
    UnifiedModuleVote,
)

__all__ = [
    "MarketAdvisor",
    "OnlineAdaptiveLearner",
    "QuantFeatureBar",
    "StrategyGenome",
    "SynthesizedStrategyResult",
    "TradeProposal",
    "UnifiedConfluenceStrategy",
    "UnifiedEvaluation",
    "UnifiedModuleVote",
    "evaluate_genome_bar",
    "extract_quant_features",
    "synthesize_strategies",
]
