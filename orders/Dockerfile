FROM maven:3.9-eclipse-temurin-21 AS build
WORKDIR /app
COPY pom.xml .
COPY src src
RUN --mount=type=cache,target=/root/.m2 mvn -B -ntp clean package
FROM eclipse-temurin:21-jre-alpine
COPY --from=build /app/target/orders-1.0.0.jar /orders.jar
USER 10001
ENTRYPOINT ["java","-jar","/orders.jar"]
