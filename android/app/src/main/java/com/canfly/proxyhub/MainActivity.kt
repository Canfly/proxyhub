package com.canfly.proxyhub

import android.Manifest
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Home
import androidx.compose.material.icons.filled.Info
import androidx.compose.material.icons.filled.List
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.filled.Star
import androidx.compose.material3.Icon
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.sp
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.repeatOnLifecycle
import com.canfly.proxyhub.updates.UpdateChecker
import com.canfly.proxyhub.ui.ConnectionScreen
import com.canfly.proxyhub.ui.LogsScreen
import com.canfly.proxyhub.ui.NodesScreen
import com.canfly.proxyhub.ui.SettingsScreen
import com.canfly.proxyhub.ui.SubsScreen
import com.canfly.proxyhub.ui.theme.Bg
import com.canfly.proxyhub.ui.theme.Panel
import com.canfly.proxyhub.ui.theme.ProxyHubTheme
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

class MainActivity : ComponentActivity() {
    private val notificationPermission =
        registerForActivityResult(ActivityResultContracts.RequestPermission()) { }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            notificationPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
        val app = application as ProxyHubApp
        val updates = UpdateChecker(applicationContext)
        setContent {
            ProxyHubTheme {
                ProxyHubRoot(app.repository, updates)
            }
        }
    }
}

@Composable
private fun ProxyHubRoot(repo: com.canfly.proxyhub.storage.AppRepository, updates: UpdateChecker) {
    val scope = rememberCoroutineScope()
    val snackbar = remember { SnackbarHostState() }
    var tab by rememberSaveable { mutableIntStateOf(0) }
    val subs by repo.subs.collectAsState(initial = emptyList())
    val nodes by repo.nodes.collectAsState(initial = emptyList())

    LaunchedEffect(Unit) { repo.ensureSelection() }

    val showMessage: (String) -> Unit = { message ->
        scope.launch {
            snackbar.currentSnackbarData?.dismiss()
            snackbar.showSnackbar(message)
        }
    }

    val lifecycle = LocalLifecycleOwner.current.lifecycle
    val updateEnabled by updates.enabled.collectAsState()
    LaunchedEffect(lifecycle, updateEnabled) {
        if (updateEnabled) lifecycle.repeatOnLifecycle(Lifecycle.State.STARTED) {
            while (true) {
                val result = updates.check()
                if (result != null && updates.shouldNotify(result)) {
                    showMessage("Доступен ProxyHub ${result.tag.removePrefix("v")}")
                }
                delay(60_000)
            }
        }
    }

    val tabs = listOf(
        Triple("Подключение", Icons.Default.Home, 0),
        Triple("Узлы", Icons.Default.List, 1),
        Triple("Подписки", Icons.Default.Star, 2),
        Triple("Логи", Icons.Default.Info, 3),
        Triple("Настройки", Icons.Default.Settings, 4),
    )

    Scaffold(
        containerColor = Bg,
        snackbarHost = { SnackbarHost(snackbar) },
        bottomBar = {
            NavigationBar(containerColor = Panel) {
                tabs.forEach { (label, icon, index) ->
                    NavigationBarItem(
                        selected = tab == index,
                        onClick = { tab = index },
                        icon = { Icon(icon, contentDescription = label) },
                        label = {
                            Text(label, fontSize = 10.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        },
                    )
                }
            }
        },
    ) { padding ->
        Box(Modifier.padding(padding)) {
            when (tab) {
                0 -> ConnectionScreen(repo, nodes, showMessage)
                1 -> NodesScreen(repo, nodes, showMessage)
                2 -> SubsScreen(repo, subs, showMessage)
                3 -> LogsScreen(showMessage)
                else -> SettingsScreen(repo, updates, showMessage)
            }
        }
    }
}
