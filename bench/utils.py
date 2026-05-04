"""
This module contains shared utility functions for the KineticMechanismBench project.
"""
import numpy as np


def bootstrap_ci(data, n_bootstrap=1000, alpha=0.05):
    """
    Calculates the bootstrap confidence interval for a given 1D array of data.
    """
    if len(data) < 2:
        return np.nan, np.nan

    bootstrap_samples = np.random.choice(data, (n_bootstrap, len(data)), replace=True)
    bootstrap_means = np.mean(bootstrap_samples, axis=1)
    
    lower_bound = np.percentile(bootstrap_means, (alpha / 2) * 100)
    upper_bound = np.percentile(bootstrap_means, (1 - alpha / 2) * 100)
    
    return lower_bound, upper_bound
