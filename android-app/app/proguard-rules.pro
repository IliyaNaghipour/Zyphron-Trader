# Keep JavaScript interface bridge methods intact under R8
-keepattributes JavascriptInterface
-keepclassmembers class ir.zyphron.trader.ui.bridge.ZyphronWebBridge {
    @android.webkit.JavascriptInterface <methods>;
}

# Keep kotlinx.serialization serializers & models
-keepattributes *Annotation*, InnerClasses
-dontnote kotlinx.serialization.AnnotationsKt
-keepclassmembers class kotlinx.serialization.json.** { *** Companion; }
-keepclasseswithmembers class kotlinx.serialization.json.** {
    kotlinx.serialization.KSerializer serializer(...);
}
-keep,includedescriptorclasses class ir.zyphron.trader.core.network.**$$serializer { *; }
-keep,includedescriptorclasses class ir.zyphron.trader.core.updater.**$$serializer { *; }
-keepclassmembers class ir.zyphron.trader.core.network.** {
    *** Companion;
}
-keepclassmembers class ir.zyphron.trader.core.updater.** {
    *** Companion;
}

# OkHttp warnings
-dontwarn okhttp3.**
-dontwarn okio.**
-dontwarn javax.annotation.**

# WorkManager, Glance, Room & entry points
-keep class ir.zyphron.trader.MainActivity { *; }
-keep class ir.zyphron.trader.ZyphronApplication { *; }
-keep class ir.zyphron.trader.service.AlertSyncWorker { *; }
-keep class ir.zyphron.trader.widget.ZyphronWidgetReceiver { *; }
-keep class * extends androidx.room.RoomDatabase { *; }
-keep class ir.zyphron.trader.core.db.** { *; }
-dontwarn androidx.room.**
