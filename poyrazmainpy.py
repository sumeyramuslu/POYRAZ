import sys
import time
import os
import tempfile
from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout,
    QHBoxLayout, QLabel, QGroupBox, QPushButton, QMessageBox
)
from PyQt5.QtCore import QThread, pyqtSignal, Qt, QUrl
from PyQt5.QtWebEngineWidgets import QWebEngineView, QWebEngineSettings
import pymavlink.mavutil as mavutil
import folium


class MavlinkThread(QThread):
    telemetri_sinyali = pyqtSignal(dict)
    hata_sinyali = pyqtSignal(str)
    baglanti_basarili = pyqtSignal()

    def __init__(self, baglanti_adresi="tcp:127.0.0.1:5762"):
        super().__init__()
        self.baglanti_adresi = baglanti_adresi
        self.aktif = True
        self.baglanti = None
        self.irtifa = 0
        self.hiz = 0
        self.ucus_modu = "Bilinmiyor"
        self.batarya_yuzdesi = -1
        self.enlem = 0
        self.boylam = 0
        self.deniz_seviyesi = 0

    def run(self):
        try:
            self.baglanti = mavutil.mavlink_connection(self.baglanti_adresi)
            self.baglanti.wait_heartbeat()
            print("MAVLink bağlantisi kuruldu.")
            self.baglanti_basarili.emit()
        except Exception as e:
            self.hata_sinyali.emit(f"Bağlanti hatasi: {str(e)}")
            return

        while self.aktif:
            try:
                msg = self.baglanti.recv_match(type='HEARTBEAT', blocking=False)
                if msg:
                    self.ucus_modu = self.mod_kod_adi(msg)

                msg = self.baglanti.recv_match(type='GLOBAL_POSITION_INT', blocking=False)
                if msg:
                    self.enlem = msg.lat / 1e7
                    self.boylam = msg.lon / 1e7
                    self.deniz_seviyesi = msg.alt / 1000.0
                    self.irtifa = msg.relative_alt / 1000.0
                    vx = msg.vx / 100.0
                    vy = msg.vy / 100.0
                    self.hiz = (vx ** 2 + vy ** 2) ** 0.5

                msg = self.baglanti.recv_match(type='BATTERY_STATUS', blocking=False)
                if msg:
                    self.batarya_yuzdesi = msg.battery_remaining

                telemetri_verisi = {
                    "irtifa": self.irtifa,
                    "hiz": self.hiz,
                    "ucus_modu": self.ucus_modu,
                    "batarya": self.batarya_yuzdesi,
                    "enlem": self.enlem,
                    "boylam": self.boylam,
                    "deniz_seviyesi": self.deniz_seviyesi,
                }
                self.telemetri_sinyali.emit(telemetri_verisi)
                time.sleep(0.05)

            except Exception as e:
                if "WinError 10061" in str(e):
                    continue
                self.hata_sinyali.emit(f"Veri okuma hatasi: {str(e)}")
                time.sleep(0.5)

    def mod_kod_adi(self, heartbeat):
        try:
            return mavutil.mode_string_v10(self.baglanti, heartbeat)
        except Exception:
            return f"MOD_{heartbeat.custom_mode}"

    def durdur(self):
        self.aktif = False
        self.wait()


class HaritaGuncelleyici:
    def __init__(self, web_view):
        self.web_view = web_view
        self.harita_dosyasi = None

    def guncelle(self, enlem, boylam):
        if self.harita_dosyasi and os.path.exists(self.harita_dosyasi):
            os.remove(self.harita_dosyasi)

        m = folium.Map(location=[enlem, boylam], zoom_start=15)
        folium.Marker([enlem, boylam], popup="IHA").add_to(m)

        with tempfile.NamedTemporaryFile(suffix=".html", delete=False) as f:
            m.save(f.name)
            self.harita_dosyasi = f.name

        self.web_view.setUrl(QUrl.fromLocalFile(self.harita_dosyasi))

class AnaPencere(QMainWindow):
    HARITA_GUNCELLEME_ARALIGI = 1.5 

    def __init__(self):
        super().__init__()
        self.setWindowTitle("POYRAZ - Yer Kontrol Istasyonu")
        self.setGeometry(100, 100, 800, 600)

        ana_widget = QWidget()
        self.setCentralWidget(ana_widget)
        ana_layout = QVBoxLayout()
        ana_widget.setLayout(ana_layout)

        telemetri_group = QGroupBox("Telemetri Verileri")
        telemetri_layout = QHBoxLayout()
        telemetri_group.setLayout(telemetri_layout)

        self.etiket_irtifa = QLabel("Irtifa: 0 m")
        self.etiket_hiz = QLabel("Hiz: 0 m/s")
        self.etiket_mod = QLabel("Uçuş Modu: Yok")
        self.etiket_batarya = QLabel("Batarya: Bilinmiyor")
        self.etiket_konum = QLabel("Konum: 0, 0")

        telemetri_layout.addWidget(self.etiket_irtifa)
        telemetri_layout.addWidget(self.etiket_hiz)
        telemetri_layout.addWidget(self.etiket_mod)
        telemetri_layout.addWidget(self.etiket_batarya)
        telemetri_layout.addWidget(self.etiket_konum)
        ana_layout.addWidget(telemetri_group)

        self.web_view = QWebEngineView()
        settings = self.web_view.settings()
        settings.setAttribute(QWebEngineSettings.LocalContentCanAccessRemoteUrls, True)
        settings.setAttribute(QWebEngineSettings.LocalContentCanAccessFileUrls, True)
        ana_layout.addWidget(self.web_view)

        buton_layout = QHBoxLayout()
        self.btn_baglan = QPushButton("SITL'ye Bağlan")
        self.btn_baglan.clicked.connect(self.baglan)
        buton_layout.addWidget(self.btn_baglan)
        ana_layout.addLayout(buton_layout)

        self.mavlink_thread = None
        self.harita_guncelleyici = HaritaGuncelleyici(self.web_view)
        self.son_harita_enlem = 0.0
        self.son_harita_boylam = 0.0
        self.son_harita_guncelleme = 0.0
        self.harita_guncelleyici.guncelle(39.0, 35.0)

    def baglan(self):
        if self.mavlink_thread and self.mavlink_thread.isRunning():
            QMessageBox.information(self, "Uyari", "Zaten bağli!")
            return

        self.mavlink_thread = MavlinkThread("tcp:127.0.0.1:5762")
        self.mavlink_thread.telemetri_sinyali.connect(self.telemetri_guncelle)
        self.mavlink_thread.hata_sinyali.connect(self.hata_goster)
        self.mavlink_thread.baglanti_basarili.connect(self.baglanti_tamamlandi)
        self.mavlink_thread.start()

        self.btn_baglan.setEnabled(False)
        self.btn_baglan.setText("Bağlaniyor...")
    def baglanti_tamamlandi(self):
        self.btn_baglan.setText("Bağli")
    def telemetri_guncelle(self, veri):
        self.etiket_irtifa.setText(f"İrtifa: {veri['irtifa']:.1f} m")
        self.etiket_hiz.setText(f"Hiz: {veri['hiz']:.1f} m/s")
        self.etiket_mod.setText(f"Uçuş Modu: {veri['ucus_modu']}")

        if veri['batarya'] >= 0:
            self.etiket_batarya.setText(f"Batarya: %{veri['batarya']:.0f}")
        else:
            self.etiket_batarya.setText("Batarya: Bilinmiyor")

        self.etiket_konum.setText(
            f"Konum: {veri['enlem']:.6f}, {veri['boylam']:.6f}"
        )

        if veri['enlem'] != 0 and veri['boylam'] != 0:
            enlem_farki = abs(self.son_harita_enlem - veri['enlem'])
            boylam_farki = abs(self.son_harita_boylam - veri['boylam'])
            simdi = time.time()

            konum_degisti = enlem_farki > 0.0001 or boylam_farki > 0.0001
            sure_doldu = (simdi - self.son_harita_guncelleme) >= self.HARITA_GUNCELLEME_ARALIGI

            if konum_degisti and sure_doldu:
                self.harita_guncelleyici.guncelle(veri['enlem'], veri['boylam'])
                self.son_harita_enlem = veri['enlem']
                self.son_harita_boylam = veri['boylam']
                self.son_harita_guncelleme = simdi

    def hata_goster(self, mesaj):
        if "WinError 10061" not in mesaj:
            QMessageBox.critical(self, "Hata", mesaj)
        self.btn_baglan.setEnabled(True)
        self.btn_baglan.setText("SITL'ye Bağlan")

    def temizle(self):
        if self.mavlink_thread:
            self.mavlink_thread.durdur()
            self.mavlink_thread = None

        if (
            self.harita_guncelleyici.harita_dosyasi
            and os.path.exists(self.harita_guncelleyici.harita_dosyasi)
        ):
            os.remove(self.harita_guncelleyici.harita_dosyasi)

    def closeEvent(self, event):
        self.temizle()
        event.accept()



if __name__ == "__main__":
    app = QApplication(sys.argv)
    pencere = AnaPencere()
    pencere.show()
    app.aboutToQuit.connect(pencere.temizle)
    sys.exit(app.exec_())