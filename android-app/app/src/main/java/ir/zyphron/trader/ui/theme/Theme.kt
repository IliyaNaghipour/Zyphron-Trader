package ir.zyphron.trader.ui.theme

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

val ZyBg0 = Color(0xFF070A0F)
val ZyBg1 = Color(0xFF0F131B)
val ZyBg2 = Color(0xFF161B26)
val ZyBorder = Color(0xFF262E3D)
val ZyText1 = Color(0xFFF0F4F8)
val ZyText2 = Color(0xFFA0ABBE)
val ZyBull = Color(0xFF10B981)
val ZyBear = Color(0xFFF43F5E)
val ZyAccent = Color(0xFF3B82F6)
val ZyWarn = Color(0xFFF59E0B)

private val ZyphronColorScheme = darkColorScheme(
    primary = ZyAccent,
    onPrimary = Color.White,
    secondary = ZyBull,
    onSecondary = Color.Black,
    error = ZyBear,
    onError = Color.White,
    background = ZyBg0,
    onBackground = ZyText1,
    surface = ZyBg1,
    onSurface = ZyText1,
    surfaceVariant = ZyBg2,
    onSurfaceVariant = ZyText2,
    outline = ZyBorder,
)

@Composable
fun ZyphronTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = ZyphronColorScheme,
        content = content,
    )
}
