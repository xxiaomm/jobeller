from dataclasses import dataclass


@dataclass(frozen=True)
class Board:
    source: str
    token: str
    company: str
    enabled: bool = True


BOARDS = (
    Board("greenhouse", "airbnb", "Airbnb"),
    Board("greenhouse", "stripe", "Stripe"),
    Board("greenhouse", "pinterest", "Pinterest"),
    Board("greenhouse", "robinhood", "Robinhood"),
    Board("greenhouse", "coinbase", "Coinbase"),
    Board("greenhouse", "reddit", "Reddit"),
    Board("greenhouse", "lyft", "Lyft"),
    Board("greenhouse", "instacart", "Instacart"),
    Board("greenhouse", "figma", "Figma"),
    Board("greenhouse", "databricks", "Databricks"),
    Board("greenhouse", "anthropic", "Anthropic"),
    Board("greenhouse", "cloudflare", "Cloudflare"),
    Board("greenhouse", "datadog", "Datadog"),
    Board("greenhouse", "mongodb", "MongoDB"),
    Board("greenhouse", "brex", "Brex"),
    Board("lever", "palantir", "Palantir"),
    Board("lever", "zoox", "Zoox"),
    Board("lever", "spotify", "Spotify"),
    Board("lever", "veeva", "Veeva"),
    Board("lever", "wealthfront", "Wealthfront"),
)
