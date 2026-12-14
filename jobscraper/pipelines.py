from scrapy.exceptions import DropItem

FLUSH_EVERY = 500


class DedupePipeline:
    def __init__(self):
        self.seen = set()

    def process_item(self, item, spider=None):
        key = item.get("url") or item.get("id")
        if not key:
            raise DropItem("Missing job url/id")
        if key in self.seen:
            raise DropItem(f"Duplicate job: {key}")
        self.seen.add(key)
        if not item.get("title") or not item.get("company"):
            raise DropItem("Missing title or company")
        return item


class MysqlPipeline:
    """Upsert crawl jobs into MySQL in batches so a long run still saves."""

    def open_spider(self, spider):
        self.jobs = []
        self.saved = 0
        try:
            from jobscraper.db import init_db, mysql_configured

            self.enabled = mysql_configured()
            if self.enabled:
                init_db()
        except Exception:
            spider.logger.exception("MySQL pipeline disabled")
            self.enabled = False

    def process_item(self, item, spider=None):
        if getattr(self, "enabled", False):
            self.jobs.append(dict(item))
            if len(self.jobs) >= FLUSH_EVERY:
                self._flush(spider)
        return item

    def close_spider(self, spider):
        if not getattr(self, "enabled", False):
            return
        self._flush(spider)
        if not self.saved:
            return
        try:
            from jobscraper.db import enrich_jobs_everify, enrich_jobs_h1b

            enrich_jobs_everify(only_unknown=True)
            enrich_jobs_h1b()
            spider.logger.info("Saved %s jobs to MySQL", self.saved)
        except Exception:
            spider.logger.exception("MySQL enrich failed")

    def _flush(self, spider):
        if not self.jobs:
            return
        batch = self.jobs
        self.jobs = []
        try:
            from jobscraper.db import upsert_jobs

            self.saved += upsert_jobs(batch)
        except Exception:
            spider.logger.exception("MySQL upsert failed")
