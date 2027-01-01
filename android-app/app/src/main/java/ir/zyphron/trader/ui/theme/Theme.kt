package ir.zyphron.trader.ui.theme

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

val ZyBg0 = Color(0xFF0B0E14)
val ZyBg1 = Color(0xFF131722)
val ZyBg2 = Color(0xFF1E222D)
val ZyBorder = Color(0xFF2A2E39)
val ZyText1 = Color(0xFFF1F5F9)
val ZyText2 = Color(0xFF94A3B8)
val ZyBull = Color(0xFF22C55E)
val ZyBear = Color(0xFFF23645)
val ZyAccent = Color(0xFF2962FF)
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
