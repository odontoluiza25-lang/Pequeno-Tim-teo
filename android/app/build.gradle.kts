plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("com.chaquo.python")
}

android {
    namespace = "com.timoteo.app"
    compileSdk = 34

    defaultConfig {
        applicationId = "com.timoteo.app"
        minSdk = 26
        targetSdk = 34
        versionCode = 9
        versionName = "9.0"
        ndk {
            abiFilters += listOf("arm64-v8a", "armeabi-v7a")
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
}

// Python embutido: o mesmo servidor do Timóteo, com Flask
chaquopy {
    defaultConfig {
        version = "3.11"
        pip {
            install("flask")
        }
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.activity:activity-ktx:1.9.0")
}

// Antes de cada build, copia a pasta assistente/ (servidor Python e páginas) para dentro do app.
// Arquivos de chave e memória NÃO são copiados, para não irem parar no APK nem no GitHub.
val copiarPython by tasks.registering(Copy::class) {
    from(rootProject.file("../assistente")) {
        exclude("LEIA-ME.txt", "gemini_key.txt", "fishkey.txt", "chave.txt", "memoria.json")
        exclude("addons/**", "imagens/**", "arquivos/**", "fonts/**")
        exclude("**/__pycache__/**", "**/*.pyc")
    }
    into("src/main/python")
}

tasks.named("preBuild") {
    dependsOn(copiarPython)
}
