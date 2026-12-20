"""Validate listing and search routes without contacting stores."""

import re
from urllib.parse import parse_qs, urlsplit

from app.catalog import get_catalog


def test_store_links_match_product_and_marketplace():
    stores = {
        "Kaspi.kz": ("kaspi.kz", r"/shop/p/[^/]+-\d+/?", "/shop/search/", "text"),
        "Золотое Яблоко": ("goldapple.kz", r"/\d+-[^/]+/?", "/catalogsearch/result/", "q"),
        "Ozon": ("ozon.kz", r"/product/[^/]+-\d+/?", "/search/", "text"),
        "Wildberries": ("www.wildberries.ru", r"/catalog/\d+/detail\.aspx", "/catalog/0/search.aspx", "search"),
        "Mon Amie": ("monamie.kz", r"/catalog/[^/]+/[^/]+/?", "/catalog/", "q"),
        "MAKEUP": ("makeup.kz", r"/product/\d+/?", "/search/", "q"),
    }
    for product in get_catalog().products:
        host, listing, search, key = stores[product.store_name]
        url = urlsplit(product.product_url)
        assert url.scheme == "https" and url.netloc == host, product.id
        if product.link_type == "direct_product":
            assert re.fullmatch(listing, url.path), product.id
        else:
            assert url.path.rstrip("/") == search.rstrip("/"), product.id
            assert parse_qs(url.query).get(key, [""])[0].strip(), product.id
