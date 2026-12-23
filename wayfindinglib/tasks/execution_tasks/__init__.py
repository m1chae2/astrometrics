"""Purpose: Observation Execution tasks.

Description: Execution layer. Queue advancement, meridian flips, fault
and guide-star-loss recovery, weather recording and divergence recording.
Execution may import Control and the Foundation; nothing outside Execution
imports it except `observatory.run`, which loads it on its first call, so the
library without this package is still a complete planning-and-control system
(`Wayfinding_Library_Architecture.md` Section 2.1, rule 3, "Execution is
optional").
"""
