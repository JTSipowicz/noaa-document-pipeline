import re
import scrapy
from pipelines import PostgresPipeline

class NoaaSpider(scrapy.Spider):
    name = "noaa"
    start_urls = ["https://repository.library.noaa.gov/view/noaa/69970"]
    custom_settings = {
        "ROBOTSTXT_OBEY": True,
        "DOWNLOAD_DELAY": 1.0,
        "AUTOTHROTTLE_ENABLED": True,
        "CONCURRENT_REQUESTS_PER_DOMAIN": 2,
        "CLOSESPIDER_ITEMCOUNT": 10,
        "FILES_STORE": "./raw",
        "ITEM_PIPELINES": {
            "scrapy.pipelines.files.FilesPipeline": 1,
            PostgresPipeline: 2,
        },
    }

    def parse(self, response):
        def get_metadata(name):
            selector = f'meta[name="{name}"]::attr(content)'
            return response.css(selector).get()

        yield {
            "source": "noaa",
            "source_id": response.url.rstrip("/").split("/")[-1],
            "title": get_metadata("citation_title"),
            "doi": get_metadata("citation_doi"),
            "year": get_metadata("citation_publication_date"),
            "authors": response.css('meta[name="citation_author"]::attr(content)').getall(),
            "file_urls": [get_metadata("citation_pdf_url")],
        }
        # discover more documents via "You May Also Like" links (or browse pages)
        for href in response.css("a::attr(href)").getall():
            if re.search(r"/view/noaa/\d+/?$", href):
                yield response.follow(href, self.parse)
