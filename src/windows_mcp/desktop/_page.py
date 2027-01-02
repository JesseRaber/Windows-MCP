"""HTML conversion loaded on the first HTML response."""

import re

from markdownify import MarkdownConverter


# A data: URL. The part before the comma names the type, as in "data:image/png;base64".
_DATA_URL = re.compile(r"^\s*(data:[^,]{0,100}).*", re.IGNORECASE | re.DOTALL)

# A link's data can be a short text to read, as in "data:text/plain,Hello". Up to this
# many characters the URL is kept.
_MAX_DATA_LINK = 200


class _PageConverter(MarkdownConverter):
    """Converts a web page to Markdown without the data of embedded files.

    A page can hold an image, a video or a download as text, in a ``data:`` URL. The
    charts of one Jupyter notebook come to hundreds of thousands of characters, which
    no model can read.
    """

    def convert_soup(self, soup):
        for attribute in ("src", "poster", "href"):
            for element in soup.find_all(attrs={attribute: _DATA_URL}):
                url = element[attribute]
                if attribute != "href" or len(url) > _MAX_DATA_LINK:
                    element[attribute] = _DATA_URL.sub(r"\1,...", url)
        return super().convert_soup(soup)
