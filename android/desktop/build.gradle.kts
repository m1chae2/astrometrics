// Purpose: Build the desktop monitor link. It is plain Kotlin with no Android code, so it can be tested on a computer.
plugins {
    alias(libs.plugins.kotlin.jvm)
    alias(libs.plugins.kotlin.serialization)
}

kotlin {
    compilerOptions {
        jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17)
    }
}

tasks.withType<JavaCompile>().configureEach {
    sourceCompatibility = "17"
    targetCompatibility = "17"
}

dependencies {
    api(libs.coroutines.core)
    // The desktop is one way to drive a telescope, behind the same interface as INDI.
    api(project(":indi"))
    implementation(libs.okhttp)
    implementation(libs.serialization.json)
    testImplementation(libs.coroutines.test)
    testImplementation(libs.junit)
    testImplementation(libs.okhttp.mockwebserver)
}

tasks.test {
    testLogging { events("passed", "skipped", "failed") }
}
