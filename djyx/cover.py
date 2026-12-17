"""Album cover of the current song."""
from PySide6.QtCore import QRectF, Qt, QUrl
from PySide6.QtGui import QBrush, QImage, QTransform
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import QWidget

from . import theme as T
from .widgets import painter

HOSTS = ("scdn.co", "spotifycdn.com")  # covers are only ever fetched from Spotify
LIMIT = 8 << 20
KEEP = 32
RADIUS = 5


def cover_url(text):
    """Returns the address to load, or None when it is not a Spotify cover."""
    url = QUrl(text.replace("https://open.spotify.com/image/", "https://i.scdn.co/image/"))
    host = url.host().lower()
    if url.scheme() == "https" and any(host == h or host.endswith("." + h) for h in HOSTS):
        return url
    return None


class Cover(QWidget):
    HINT = "Cover", "Album cover of the song playing in Spotify."

    def __init__(self, size):
        super().__init__()
        self.setFixedSize(size, size)
        self.net = QNetworkAccessManager(self)
        self.net.setTransferTimeout(10000)
        self.cache = {}
        self.wanted, self.image, self.scaled = "", None, None

    def load(self, text):
        if text == self.wanted:
            return
        self.wanted = text
        self.show_image(self.cache.get(text))
        url = cover_url(text)
        if self.image is None and url:
            reply = self.net.get(QNetworkRequest(url))
            reply.downloadProgress.connect(lambda got, _: got > LIMIT and reply.abort())
            reply.finished.connect(lambda: self._done(text, reply))

    def _done(self, text, reply):
        ok = reply.error() == QNetworkReply.NetworkError.NoError
        image = QImage.fromData(reply.readAll()) if ok else QImage()
        reply.deleteLater()
        if not image.isNull():
            self.cache[text] = image
            while len(self.cache) > KEEP:
                del self.cache[next(iter(self.cache))]
        if text == self.wanted:  # a slow reply must not replace the cover of a newer song
            self.show_image(None if image.isNull() else image)
            if image.isNull():
                self.wanted = ""  # lets the next update from the player try again

    def show_image(self, image):
        self.image, self.scaled = image, None
        self.update()

    def paintEvent(self, _):
        p = painter(self)
        if self.image is None:
            r = QRectF(self.rect())
            p.setPen(T.LINE)
            p.setBrush(T.PANEL)
            p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), RADIUS, RADIUS)
            p.setBrush(T.RAISED)
            p.drawEllipse(r.center(), r.width() * 0.32, r.width() * 0.32)
            p.setBrush(T.PANEL)
            p.drawEllipse(r.center(), r.width() * 0.08, r.width() * 0.08)
            return
        side = round(self.width() * self.devicePixelRatioF())
        if self.scaled is None or self.scaled.width() != side:
            k = min(self.image.width(), self.image.height())
            square = self.image.copy((self.image.width() - k) // 2, (self.image.height() - k) // 2, k, k)
            self.scaled = square.scaled(side, side, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        # Painting the image as a brush keeps the corners smooth; a clip path would leave them jagged.
        brush = QBrush(self.scaled)
        k = self.width() / side
        brush.setTransform(QTransform.fromScale(k, k))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(brush)
        p.drawRoundedRect(QRectF(self.rect()), RADIUS, RADIUS)
