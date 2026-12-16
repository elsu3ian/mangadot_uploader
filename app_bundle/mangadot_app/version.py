"""The one place the app's version lives, plus where updates come from.

tools/release.py refuses to build a release when the git tag, this constant,
mangadot.py's __version__ and CHANGELOG.md do not agree.
"""

__version__ = "3.1.0"

REPO_URL = "https://github.com/elsu3ian/mangadot_uploader"
RELEASES_URL = REPO_URL + "/releases"

# The Ed25519 public keys (base64, 32 bytes each) a release may be signed with.
# Empty means "no key set up yet": the app then only tells people that a new
# version exists and links to the release page; it never installs anything.
# Put the line printed by `python tools/release.py keygen` here. Two entries are
# only needed while changing from an old key to a new one.
UPDATE_PUBLIC_KEYS = ("VUtPsappJs6raizuiI4an/cPPHpLig+SMEOVYUxNbQw=",)
