// Purpose: Name the parts of the project and say where their libraries come from.
pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}
dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        mavenCentral()
    }
}
rootProject.name = "astrometrics-android"
include(":indi")
include(":desktop")
// -PwithoutApp builds and tests the two connections alone, with no Android tools.
if (!providers.gradleProperty("withoutApp").isPresent) include(":app")
