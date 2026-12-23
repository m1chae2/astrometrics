"""Purpose: Init file for the quality-statement domain model group.

Description: The one vocabulary of the reviews of a night: statements and the
row shape of the rule table. Plain Pydantic schema with no behavior beyond
field checks. The models import `astrometricslib` only from its package root.
Nothing here is ever stored: statements are recomputed each time they are
read.
"""
