"""The photo division (Phase 10): measurements, edit recipes, the photo engine adapter and checks.

The photo software is DaVinci Resolve (its Photo page, scripted through the published API from 21.1.2). The edit
recipe in `recipe.py` is the single description of what is done to a photo; the Resolve engine turns it into
Resolve calls, and the local engine (tests and machines without Resolve) applies the same recipe to the pixels and
says that it is not Resolve. Originals are only ever read.
"""
