"""PoE ML training package.

Contains scripts to collect, validate, train, and evaluate a logistic
regression model for Proof of Effort session classification.

Designed to run on modest hardware (laptop): no GPU, no deep learning,
just scikit-learn logistic regression with standardized features.
"""

__all__ = [
    "collect_training_data",
    "validate_training_data",
    "train_model",
    "evaluate_model",
]
